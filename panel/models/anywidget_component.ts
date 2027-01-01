import type * as p from "@bokehjs/core/properties"
import {uuid4} from "@bokehjs/core/util/string"
import {isPlainObject} from "@bokehjs/core/util/types"
import type {Transform} from "sucrase"

import {discard_if_removed} from "./layout"
import {DataEvent, type ESMEvent, ReactiveESM, ReactiveESMView} from "./reactive_esm"

type BinaryBuffer = ArrayBuffer | ArrayBufferView
type Handler = {owner: unknown, cb: (...args: any[]) => void}
type PendingMsg = {content: any, buffers: DataView[], seen: Set<unknown>}
type InvokeOptions = {buffers?: BinaryBuffer[], signal?: AbortSignal}

const COMMAND_RESPONSE = "anywidget-command-response"
const MAX_PENDING_MSGS = 64

function to_array_buffer(buf: BinaryBuffer): ArrayBuffer {
  return buf instanceof ArrayBuffer ? buf : new Uint8Array(buf.buffer, buf.byteOffset, buf.byteLength).slice().buffer
}

const DECODED = new WeakMap<object, unknown>()

// Jupyter hands out buffers as DataView. Cached, so `get` returns the same object until it changes.
function decode_trait(value: any): any {
  if (value === null || typeof value !== "object") {
    return value
  }
  if (!DECODED.has(value)) {
    let decoded = value
    if (value instanceof ArrayBuffer) {
      decoded = new DataView(value)
    } else if (Array.isArray(value)) {
      const items = value.map(decode_trait)
      decoded = items.some((item, i) => item !== value[i]) ? items : value
    } else if (isPlainObject(value)) {
      const items = Object.entries(value).map(([k, v]) => [k, decode_trait(v)])
      decoded = items.some(([k, v]) => v !== value[k]) ? Object.fromEntries(items) : value
    }
    DECODED.set(value, decoded)
  }
  return DECODED.get(value)
}

// Follows JSON.stringify, except for buffers.
function encode_trait(value: any): any {
  if (value === null || typeof value !== "object") {
    return value ?? null
  } else if (value instanceof ArrayBuffer || ArrayBuffer.isView(value)) {
    return to_array_buffer(value)
  } else if (typeof value.toJSON === "function") {
    return encode_trait(value.toJSON())
  } else if (Array.isArray(value)) {
    return value.map(encode_trait)
  }
  return Object.fromEntries(Object.entries(value).filter(([, v]) => v !== undefined).map(([k, v]) => [k, encode_trait(v)]))
}

function cleanup_on_abort(signal: AbortSignal, cleanup: unknown, props?: unknown): void {
  const run = async () => {
    try {
      await (cleanup as any)(props)
    } catch (e) {
      console.warn("Error cleaning up AnyWidgetComponent:", e)
    }
  }
  if (typeof cleanup === "function") {
    signal.aborted ? void run() : signal.addEventListener("abort", run, {once: true})
  }
}

function remove_handlers(handlers: Set<Handler>, owner: unknown, cb?: Handler["cb"] | null): void {
  for (const handler of handlers) {
    if (handler.owner === owner && (cb == null || handler.cb === cb)) {
      handlers.delete(handler)
    }
  }
}

function invoke(model: AnyWidgetComponent, name: string, msg?: unknown, options: InvokeOptions = {}): Promise<[any, DataView[]]> {
  const id = uuid4()
  const signal = options.signal ?? AbortSignal.timeout(3000)
  const handlers = model.handlers["msg:custom"]
  return new Promise((resolve, reject) => {
    signal.throwIfAborted()
    const settle = (finish: () => void) => {
      remove_handlers(handlers, id)
      signal.removeEventListener("abort", on_abort)
      finish()
    }
    const on_abort = () => settle(() => reject(signal.reason))
    handlers.add({owner: id, cb: (data: any, buffers: DataView[]) => {
      if (data?.id === id && data.kind === COMMAND_RESPONSE) {
        settle(() => "error" in data ? reject(new Error(data.error)) : resolve([data.response, buffers]))
      }
    }})
    signal.addEventListener("abort", on_abort)
    model.send_custom({id, kind: "anywidget-command", name, msg}, options.buffers)
  })
}

class AnyWidgetModelAdapter {
  declare model: AnyWidgetComponent
  declare model_changes: any
  declare data_changes: any
  declare view: AnyWidgetComponentView | null
  declare signal: AbortSignal

  constructor(model: AnyWidgetComponent, signal: AbortSignal) {
    this.view = null
    this.model = model
    this.signal = signal
    this.model_changes = {}
    this.data_changes = {}
    for (const name of ["get", "set", "save_changes", "send", "on", "off"] as const) {
      (this as any)[name] = this[name].bind(this)
    }
  }

  get(name: any) {
    const {trait_prefix} = this.model
    if (trait_prefix) {
      const field = trait_prefix + name
      return decode_trait(field in this.data_changes ? this.data_changes[field] : this.model.data.attributes[field])
    }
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
    const {trait_prefix} = this.model
    if (trait_prefix) {
      name = trait_prefix + name
      value = encode_trait(value)
    }
    if (name.split(".")[0] in this.model.data.attributes) {
      this.data_changes = {...this.data_changes, [name]: value}
    } else if (name in this.model.attributes) {
      this.model_changes = {...this.model_changes, [name]: value}
    }
  }

  save_changes() {
    this._apply_changes()
    this.model.emit_change()
  }

  _apply_changes() {
    const {model_changes} = this
    this.model_changes = {}
    this.model.setv(model_changes)
    for (const key of Object.keys(this.data_changes)) {
      // A change handler that saves applies the remaining changes itself.
      if (!(key in this.data_changes)) {
        continue
      }
      const {[key]: value, ...remaining} = this.data_changes
      this.data_changes = remaining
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
        targetModel.setv({[propPath[propPath.length - 1]]: value})
      } else {
        console.warn(`Skipping '${key}': Final property '${propPath[propPath.length - 1]}' not found.`)
      }
    }
  }

  send(content: unknown, callbacks?: any, buffers?: BinaryBuffer[]): void {
    this.model.send_custom(content, buffers ?? callbacks?.buffers)
  }

  _watch(name: string, cb: Handler["cb"]) {
    const field = this.model.trait_prefix + name
    // Widgets written for Jupyter can rely on the arguments Backbone passes.
    this.model.watch(this.view, field, !this.model.trait_prefix ? cb : () => {
      const value = this.get(name)
      cb(Object.assign(Object.create(this), {changed: {[name]: value}}), value)
    })
    Object.assign(this.model._esm_watchers.get(field)?.at(-1) ?? {}, {orig: cb})
  }

  on(events: string, cb: Handler["cb"]) {
    // An async render or initialize may get here after it was torn down.
    if (this.signal.aborted) {
      return
    }
    for (const event of events.trim().split(/\s+/)) {
      if (event.startsWith("change:")) {
        this._watch(event.slice("change:".length), cb)
      } else if (event in this.model.handlers) {
        this.model.handlers[event].add({owner: this.view, cb})
        queueMicrotask(() => this.model.deliver())
      } else {
        console.error(`Event of type '${event}' not recognized.`)
      }
    }
  }

  off(events?: string | null, cb?: Handler["cb"] | null) {
    // By now the view's handlers may be those of its next render.
    if (this.signal.aborted) {
      return
    }
    if (!events) {
      this.model.remove_owner(this.view, cb)
      return
    }
    for (const event of events.trim().split(/\s+/)) {
      if (event.startsWith("change:")) {
        this.model.unwatch(this.view, this.model.trait_prefix + event.slice("change:".length), cb)
      } else if (event in this.model.handlers) {
        remove_handlers(this.model.handlers[event], this.view, cb)
      } else {
        console.error(`Event of type '${event}' not recognized.`)
      }
    }
  }
}

class AnyWidgetAdapter extends AnyWidgetModelAdapter {
  declare view: AnyWidgetComponentView

  constructor(view: AnyWidgetComponentView, signal: AbortSignal) {
    super(view.model, signal)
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
  const {container, model} = view
  view._teardown_render()
  const {signal} = view._controller = new AbortController()
  const adapter = new AnyWidgetAdapter(view, signal)
  const render = () => {
    view._rendering = new Promise<any>((resolve) => resolve(view.render_fn?.({
      view, model: adapter, data: model.data, el: container, signal, experimental: model.experimental,
    }))).then((cleanup) => {
      cleanup_on_abort(signal, cleanup, {model: adapter, el: container})
      if (!signal.aborted) {
        view._rendering = null
        view.after_rendered()
      }
    }).finally(() => {
      if (!signal.aborted) {
        model.deliver()
        model._pending_msgs = null
      }
    })
  }
  if (model.initialized === null) {
    render()
  } else {
    // Not returned, a slow initialize must not hold up the rest of the page.
    model.initialized.then((ok) => ok && !signal.aborted && render())
  }
}

const ANYWIDGET_RENDER_MODULE = Promise.resolve({default: {render: render_anywidget}})

export class AnyWidgetComponentView extends ReactiveESMView {
  declare model: AnyWidgetComponent
  _controller: AbortController | null = null
  _rendering: Promise<void> | null = null
  _changed_children: string[] = []

  override initialize(): void {
    super.initialize()
    for (const child of this.model.children) {
      this.connect(this.model.data.properties[child].change, () => this._changed_children.push(child))
    }
  }

  _teardown_render(): void {
    this._controller?.abort()
    this.model.remove_owner(this)
  }

  override render_esm(): void {
    this._rendering = null
    this._teardown_render()
    super.render_esm()
  }

  override disconnect_signals(): void {
    super.disconnect_signals()
    this.model.remove_owner(this)
  }

  override remove(): void {
    super.remove()
    this._controller?.abort()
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
      this._teardown_render()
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

  export type Props = ReactiveESM.Props & {
    trait_prefix: p.Property<string>
  }
}

export interface AnyWidgetComponent extends AnyWidgetComponent.Attrs {}

export class AnyWidgetComponent extends ReactiveESM {
  declare properties: AnyWidgetComponent.Props
  override sucrase_transforms: Transform[] = ["typescript", "jsx"]
  // Rewriting ?. and class fields breaks some minified bundles.
  override sucrase_es_transforms: boolean = false
  handlers: Record<string, Set<Handler>> = {change: new Set(), "msg:custom": new Set()}
  experimental = {invoke: (name: string, msg?: unknown, options?: InvokeOptions) => invoke(this, name, msg, options)}
  // Settles once an async `initialize` has, null if there is nothing to wait for.
  initialized: Promise<boolean> | null = null
  // Messages from before the first render, null once that is done.
  _pending_msgs: PendingMsg[] | null = []
  _init_controller: AbortController | null = null
  _change_queued: boolean = false
  _destroyed: boolean = false

  constructor(attrs?: Partial<AnyWidgetComponent.Attrs>) {
    super(attrs)
  }

  override connect_signals(): void {
    super.connect_signals()
    this.connect(this.change, () => this._queue_change())
    this.connect(this.data.change, () => this._queue_change())
  }

  send_custom(content: unknown, buffers?: BinaryBuffer[]): void {
    // Jupyter sends JSON, which e.g. drops undefined where Bokeh raises.
    const data = content === undefined ? null : JSON.parse(JSON.stringify(content))
    this.trigger_event(new DataEvent(data, buffers?.length ? Array.from(buffers, to_array_buffer) : undefined))
  }

  protected override _dispatch_esm_event(event: ESMEvent): void {
    super._dispatch_esm_event(event)
    const {data, buffers} = event
    const msg = {content: data as any, buffers: (buffers ?? []).map((b) => new DataView(b)), seen: new Set<unknown>()}
    if (this._pending_msgs === null || msg.content?.kind === COMMAND_RESPONSE) {
      this.deliver([msg])
      return
    }
    this._pending_msgs.push(msg)
    this._pending_msgs.splice(0, this._pending_msgs.length - MAX_PENDING_MSGS)
    this.deliver()
  }

  deliver(msgs: PendingMsg[] = this._pending_msgs ?? []): void {
    for (const {content, buffers, seen} of [...msgs]) {
      // Tracked by owner, a handler it adds later must not get old messages.
      const handlers = [...this.handlers["msg:custom"]].filter(({owner}) => !seen.has(owner))
      handlers.forEach(({owner}) => seen.add(owner))
      for (const {cb} of handlers) {
        try {
          cb(content, buffers)
        } catch (e) {
          console.error("Error in msg:custom handler:", e)
        }
      }
    }
  }

  // Bokeh applies an update from Python one property at a time.
  _queue_change(): void {
    if (!this._change_queued) {
      this._change_queued = true
      queueMicrotask(() => this.emit_change())
    }
  }

  emit_change(): void {
    if (this._change_queued) {
      this._change_queued = false
      for (const {cb} of [...this.handlers.change]) {
        cb()
      }
    }
  }

  remove_owner(owner: AnyWidgetComponentView | null, cb?: Handler["cb"] | null): void {
    this.disconnect_watchers(owner, cb)
    for (const handlers of Object.values(this.handlers)) {
      remove_handlers(handlers, owner, cb)
    }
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

  _abort_initialize(): void {
    this._init_controller?.abort()
    this.initialized = null
    this.remove_owner(null)
  }

  override async recompile(): Promise<void> {
    this._abort_initialize()
    return super.recompile()
  }

  protected override _run_initializer(initialize: (props: any) => any): void {
    if (this._destroyed) {
      return
    }
    this._abort_initialize()
    const {signal} = this._init_controller = new AbortController()
    const out = initialize({model: new AnyWidgetModelAdapter(this, signal), signal, experimental: this.experimental})
    if (out instanceof Promise) {
      this.initialized = out.then((cleanup) => {
        cleanup_on_abort(signal, cleanup)
        return true
      }, (e) => {
        console.error(`Could not initialize module due to error: ${e}`)
        return false
      })
    } else {
      cleanup_on_abort(signal, out)
    }
  }

  override destroy(): void {
    this._destroyed = true
    this._abort_initialize()
    super.destroy()
  }

  static override __module__ = "panel.models.esm"

  static {
    this.prototype.default_view = AnyWidgetComponentView
    this.define<AnyWidgetComponent.Props>(({Str}) => ({
      trait_prefix: [ Str, "" ],
    }))
  }
}
