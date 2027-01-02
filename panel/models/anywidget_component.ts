import type * as p from "@bokehjs/core/properties"
import type {Transform} from "sucrase"

import {get_property, resolve_property} from "./component_host"
import type {AnyWidgetModel, ChildOptions} from "./component_host"
import {discard_if_removed} from "./layout"
import {ReactiveESM, ReactiveESMView} from "./reactive_esm"

class AnyWidgetModelAdapter {
  declare model: AnyWidgetComponent
  declare model_changes: any
  declare data_changes: any

  constructor(model: AnyWidgetComponent) {
    this.model = model
    this.model_changes = {}
    this.data_changes = {}
  }

  get id() { return this.model.id }
  get kind() { return this.model.class_name }
  get constants() { return this.model.data.esm_constants }
  get tags() { return this.model.tags }

  get(name: string) {
    const value = get_property(this.model, name)
    return value instanceof ArrayBuffer ? new DataView(value) : value
  }

  set(name: string, value: any) {
    if (name !== "tags" && name.split(".")[0] in this.model.data.attributes) {
      this.data_changes = {...this.data_changes, [name]: value}
    } else if (name.includes(".") && name.split(".")[0] in this.model.properties) {
      this.data_changes = {...this.data_changes, [name]: value}
    } else if (name in this.model.attributes) {
      this.model_changes = {...this.model_changes, [name]: value}
    }
  }

  save_changes() {
    this.model.setv(this.model_changes)
    this.model_changes = {}
    for (const key in this.data_changes) {
      const {target, name} = resolve_property(this.model, key)
      if (target?.properties?.[name] != null) {
        target.setv({[name]: this.data_changes[key]})
      } else {
        console.warn(`Skipping '${key}': property not found.`)
      }
    }
    this.data_changes = {}
  }

  on(event: string, cb: () => void): () => void {
    if (event.startsWith("change:")) {
      this.model.watch(null, event.slice("change:".length), cb)
    } else {
      console.error(`Event of type '${event}' not recognized.`)
    }
    return () => this.off(event, cb)
  }

  off(event: string, cb: () => void) {
    if (event.startsWith("change:")) {
      this.model.unwatch(null, event.slice("change:".length), cb)
    } else {
      console.error(`Event of type '${event}' not recognized.`)
    }
  }
}

class AnyWidgetAdapter extends AnyWidgetModelAdapter implements AnyWidgetModel {
  constructor(readonly view: AnyWidgetComponentView) {
    super(view.model)
  }

  override on(event: string | string[], cb: () => void): () => void {
    return this.view.model_proxy.on(event, cb)
  }

  override off(event: string | string[], cb: () => void): void {
    this.view.model_proxy.off(event, cb)
  }

  get_child(name: string): HTMLElement | HTMLElement[] | undefined {
    const children = this.view.model_proxy.get_child(name)
    return Array.isArray(children) ? children.filter((el) => el != null) : children
  }

  children(name: string) { return this.view.host.children(name) }
  render_children(name: string, options?: ChildOptions) {
    return this.view.host.render_children(name, options) as HTMLElement | HTMLElement[] | undefined
  }
  send_msg(data: unknown) { this.view.model_proxy.send_msg(data) }
  send_event(name: string, event: Event) { this.view.model_proxy.send_event(name, event) }
}

function render_anywidget(view: AnyWidgetComponentView): void {
  if (view.is_destroyed) {
    return
  }
  const props = {view, host: view.host, model: view.adapter, data: view.model.data, el: view.container}
  const rendering = view._rendering = new Promise<any>((resolve) => resolve(view.render_fn!(props))).then((cleanup) => {
    const destroy = async () => typeof cleanup === "function" && cleanup(props)
    if (view.is_destroyed || rendering !== view._rendering) {
      return void destroy()
    }
    view._rendering = null
    view.destroyer = () => { view.destroyer = null; void destroy() }
    view.after_rendered()
  })
}

const ANYWIDGET_RENDER_MODULE = Promise.resolve({default: {render: render_anywidget}})

export class AnyWidgetComponentView extends ReactiveESMView {
  declare model: AnyWidgetComponent
  adapter: AnyWidgetAdapter
  destroyer: (() => void) | null = null
  _rendering: Promise<void> | null = null
  _changed_children: string[] = []

  override initialize(): void {
    super.initialize()
    this.host_model = this.adapter = new AnyWidgetAdapter(this)
    for (const child of this.model.children) {
      this.connect(this.model.data.properties[child].change, () => this._changed_children.push(child))
    }
  }

  override render_esm(): void {
    this._rendering = null
    this._event_handlers = []
    this.destroyer?.()
    super.render_esm()
  }

  override remove(): void {
    super.remove()
    this.destroyer?.()
  }

  protected override async _update_children_pass(): Promise<void> {
    const {length} = this._changed_children
    // A change that arrives during the build has a pass of its own.
    if (discard_if_removed(this, await this.build_child_views()) || this._changed_children.length > length) {
      return
    }
    const changed = this._changed_children.splice(0)
    const watchers = changed.flatMap((child) => this.model._esm_watchers.get(child) ?? [])
    watchers.filter(({view}) => view === this).forEach(({orig}) => void (async () => orig())())
    // Renders share the container, so they must not overlap.
    await this._rendering?.catch(() => {})
    if (changed.some((child) => this.accessed_children.includes(child))) {
      this.destroyer?.()
      this._stale_children = true
      await super._update_children_pass()
    }
  }

  override after_rendered(): void {
    this.render_children()
    this._rendered = true
  }
}

export namespace AnyWidgetComponent {
  export type Attrs = p.AttrsOf<Props>

  export type Props = ReactiveESM.Props
}

export interface AnyWidgetComponent extends AnyWidgetComponent.Attrs {}

export class AnyWidgetComponent extends ReactiveESM {
  declare properties: AnyWidgetComponent.Props
  override sucrase_transforms: Transform[] = ["typescript", "jsx"]

  constructor(attrs?: Partial<AnyWidgetComponent.Attrs>) {
    super(attrs)
  }

  override watch(view: ReactiveESMView | null, prop: string, cb: any, force: boolean = false): void {
    super.watch(view, prop, cb, force)
    if (view != null && this.children.includes(prop)) {
      // The view calls child handlers itself, before the next render cleans up their elements.
      const watcher = this._esm_watchers.get(prop)!.at(-1)!
      watcher.signal.disconnect(watcher.cb)
    }
  }

  protected override _render_module(): Promise<any> {
    return ANYWIDGET_RENDER_MODULE
  }

  protected override _run_initializer(initialize: (props: any) => void): void {
    const props = {model: new AnyWidgetModelAdapter(this)}
    initialize(props)
  }

  static override __module__ = "panel.models.esm"

  static {
    this.prototype.default_view = AnyWidgetComponentView
  }
}
