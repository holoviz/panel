import type * as p from "@bokehjs/core/properties"
import type {Transform} from "sucrase"

import {discard_if_removed} from "./layout"
import {ReactiveESM, ReactiveESMView} from "./reactive_esm"

class AnyWidgetModelAdapter {
  declare model: AnyWidgetComponent
  declare model_changes: any
  declare data_changes: any
  declare view: AnyWidgetComponentView | null

  constructor(model: AnyWidgetComponent) {
    this.view = null
    this.model = model
    this.model_changes = {}
    this.data_changes = {}
  }

  get(name: any) {
    let value
    const propPath = name.split(".")
    let targetModel: any = this.model.data

    for (let i = 0; i < propPath.length - 1; i++) {
      if (targetModel && targetModel.attributes && propPath[i] in targetModel.attributes) {
        targetModel = targetModel.attributes[propPath[i]]
      } else {
        // Stop if any part of the path is missing
        targetModel = null
        break
      }
    }

    if (targetModel && targetModel.attributes && propPath[propPath.length - 1] in targetModel.attributes) {
      value = targetModel.attributes[propPath[propPath.length - 1]]
    } else {
      value = this.model.attributes[name]
    }

    if (value instanceof ArrayBuffer) {
      value = new DataView(value)
    }

    return value
  }

  set(name: string, value: any) {
    if (name.split(".")[0] in this.model.data.attributes) {
      this.data_changes = {...this.data_changes, [name]: value}
    } else if (name in this.model.attributes) {
      this.model_changes = {...this.model_changes, [name]: value}
    }
  }

  save_changes() {
    this.model.setv(this.model_changes)
    this.model_changes = {}
    for (const key in this.data_changes) {
      const propPath = key.split(".")
      let targetModel: any = this.model.data
      for (let i = 0; i < propPath.length - 1; i++) {
        if (targetModel && targetModel.attributes && propPath[i] in targetModel.attributes) {
          targetModel = targetModel.attributes[propPath[i]]
        } else {
          console.warn(`Skipping '${key}': '${propPath[i]}' does not exist.`)
          targetModel = null
          break
        }
      }
      if (targetModel && targetModel.attributes && propPath[propPath.length - 1] in targetModel.attributes) {
        targetModel.setv({[propPath[propPath.length - 1]]: this.data_changes[key]})
      } else {
        console.warn(`Skipping '${key}': Final property '${propPath[propPath.length - 1]}' not found.`)
      }
    }
    this.data_changes = {}
  }

  on(event: string, cb: () => void) {
    if (event.startsWith("change:")) {
      this.model.watch(this.view, event.slice("change:".length), cb)
    } else if (event === "msg:custom" && this.view) {
      this.view.on_event(cb)
    } else {
      console.error(`Event of type '${event}' not recognized.`)
    }
  }

  off(event: string, cb: () => void) {
    if (event.startsWith("change:")) {
      this.model.unwatch(this.view, event.slice("change:".length), cb)
    } else if (event === "msg:custom" && this.view) {
      this.view.remove_on_event(cb)
    } else {
      console.error(`Event of type '${event}' not recognized.`)
    }
  }
}

class AnyWidgetAdapter extends AnyWidgetModelAdapter {
  declare view: AnyWidgetComponentView

  constructor(view: AnyWidgetComponentView) {
    super(view.model)
    this.view = view
  }

  get_child(name: any): HTMLElement | HTMLElement[] | undefined {
    const children = this.view.model_proxy.get_child(name)
    return Array.isArray(children) ? children.filter((el) => el != null) : children
  }
}

function render_anywidget(view: AnyWidgetComponentView): void {
  if (view.is_destroyed) {
    return
  }
  const props = {view, model: view.adapter, data: view.model.data, el: view.container}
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
    this.adapter = new AnyWidgetAdapter(this)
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
