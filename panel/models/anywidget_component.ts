import {server_event} from "@bokehjs/core/bokeh_events"
import type * as p from "@bokehjs/core/properties"
import {serialize} from "@bokehjs/core/serialization"
import {uuid4} from "@bokehjs/core/util/string"
import {isPlainObject} from "@bokehjs/core/util/types"
import type {Transform} from "sucrase"

import {discard_if_removed} from "./layout"
import {DataEvent, ESMEvent, ReactiveESM, ReactiveESMView} from "./reactive_esm"

type BinaryBuffer = ArrayBuffer | ArrayBufferView
type Handler = {owner: unknown, cb: (...args: any[]) => void}
type PendingMsg = {content: any, buffers: DataView[], seen: Set<unknown>}
type InvokeOptions = {buffers?: BinaryBuffer[], signal?: AbortSignal}

const COMMAND_RESPONSE = "anywidget-command-response"
const MAX_PENDING_MSGS = 64

class WidgetEvent extends DataEvent {
  constructor(override event_name: string, data: unknown, buffers?: ArrayBuffer[]) {
    super(data, buffers)
  }

  protected override get event_values() {
    // Bokeh would send all of a model that was added since the last event, and fails on its _defs.
    return {...super.event_values, model: {[serialize]: () => this.origin!.ref()}}
  }
}

@server_event("state_event")
class StateEvent extends ESMEvent {}

function to_array_buffer(buf: BinaryBuffer): ArrayBuffer {
  if (buf instanceof ArrayBuffer) {
    return buf
  }
  // A buffer that was created in an iframe is not an instance of this window's ArrayBuffer.
  const bytes = ArrayBuffer.isView(buf) ? new Uint8Array(buf.buffer, buf.byteOffset, buf.byteLength) : new Uint8Array(buf)
  return bytes.slice().buffer
}

const DECODED = new WeakMap<object, unknown>()

function map_items(value: any, convert: (item: any) => any): any {
  const entries = Object.entries(value).filter(([, item]) => item !== undefined)
  return Array.isArray(value) ? value.map((item) => convert(item)) : Object.fromEntries(entries.map(([k, v]) => [k, convert(v)]))
}

// Jupyter hands out buffers as DataView. A copy, so edits don't change what `setv` compares with.
function decode_trait(value: any): any {
  if (value instanceof ArrayBuffer) {
    return new DataView(value.slice(0))
  }
  return value?.constructor === Array || isPlainObject(value) ? map_items(value, decode_trait) : value
}

// Follows JSON.stringify, except for buffers.
function encode_trait(value: any): any {
  if (value === null || typeof value !== "object") {
    return value ?? null
  } else if (Object.prototype.toString.call(value) === "[object ArrayBuffer]" || ArrayBuffer.isView(value)) {
    return to_array_buffer(value)
  }
  return typeof value.toJSON === "function" ? encode_trait(value.toJSON()) : map_items(value, encode_trait)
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
    try {
      model.send_custom({id, kind: "anywidget-command", name, msg}, options.buffers)
    } catch (e) {
      settle(() => reject(e))
    }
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
      const value = {...this.model.data.attributes, ...this.data_changes}[trait_prefix + name]
      if (value instanceof Object && !DECODED.has(value)) {
        DECODED.set(value, decode_trait(value))
      }
      return DECODED.get(value) ?? value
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
      if (trait_prefix + name in this.model.data.attributes) {
        this.data_changes = {...this.data_changes, [trait_prefix + name]: encode_trait(value)}
      }
    } else if (name.split(".")[0] in this.model.data.attributes) {
      this.data_changes = {...this.data_changes, [name]: value}
    } else if (name in this.model.attributes) {
      this.model_changes = {...this.model_changes, [name]: value}
    }
  }

  save_changes() {
    const {data_changes, model} = this
    if (!model.trait_prefix) {
      this._apply_changes()
    } else if (Object.keys(data_changes).length > 0) {
      this.data_changes = {}
      // First, as a change handler may save or send something itself.
      const save = model._last_save += 1
      Object.keys(data_changes).forEach((field) => model._saved_in[field] = save)
      model.trigger_event(new WidgetEvent("save_event", {...data_changes, save}))
      model.data.setv(data_changes, {sync: false})
    }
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
  const {container, model} = view
  // Without a render module the ESM changed since this render was requested.
  if (view.is_destroyed || model.render_module === null) {
    return
  }
  view._teardown_render()
  const {signal} = view._controller = new AbortController()
  const adapter = new AnyWidgetAdapter(view, signal)
  // A late failure must not touch the view's next render.
  const dispose = () => {
    if (!signal.aborted) {
      view._teardown_render()
      model.release(view)
    }
  }
  const render = () => {
    const props = {view, model: adapter, data: model.data, el: container, signal, experimental: model.experimental}
    view._rendering = new Promise<any>((resolve) => {
      try {
        resolve(view.render_fn?.(props))
      } catch (e) {
        // Right away, before its handlers get the queued messages.
        dispose()
        throw e
      }
    }).then((cleanup) => {
      cleanup_on_abort(signal, cleanup, props)
      if (!signal.aborted) {
        view._rendering = null
        view.after_rendered()
      }
    }, (error) => {
      dispose()
      throw error
    }).finally(() => {
      if (!signal.aborted) {
        model.release(view)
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
    // Before the abort, a cleanup function that saves must not call them.
    this._event_handlers = []
    this.model.remove_owner(this)
    this._controller?.abort()
  }

  override render_esm(): void {
    this._rendering = null
    this._teardown_render()
    super.render_esm()
  }

  override remove(): void {
    super.remove()
    // A view that never started to render leaves the messages to its replacement.
    const started = this._rendering !== null && !this._controller?.signal.aborted
    this._teardown_render()
    if (started || this.model._early_views !== null) {
      this.model.release(this)
    }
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
    const controller = this._controller
    await this._rendering?.catch(() => {})
    // A render that started in the meantime already has the new children.
    if (controller === this._controller && changed.some((child) => this.accessed_children.includes(child))) {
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
  // Messages for handlers that the first renders have yet to add, null once those are done.
  _pending_msgs: PendingMsg[] | null = []
  // The views whose first render isn't done, null while that is all of them.
  _early_views: Set<unknown> | null = null
  _init_controller: AbortController | null = null
  _change_queued: boolean = false
  _handler_depth: number = 0
  _destroyed: boolean = false
  // Counts the saves, and has the last one of each field.
  _last_save: number = 0
  _saved_in: Record<string, number> = {}

  constructor(attrs?: Partial<AnyWidgetComponent.Attrs>) {
    super(attrs)
  }

  override connect_signals(): void {
    super.connect_signals()
    this.connect(this.change, () => this._queue_change())
    this.connect(this.data.change, () => this._queue_change())
    this.on_event(StateEvent, ({data}) => {
      const {save, ...state} = data as any
      // Python has yet to handle, and if needed correct, what was saved after that.
      const current = Object.entries(state).filter(([field]) => !(this._saved_in[field] > save))
      this.data.setv(Object.fromEntries(current), {sync: false})
    })
  }

  send_custom(content: unknown, buffers?: BinaryBuffer[]): void {
    // Jupyter sends JSON, which e.g. drops undefined where Bokeh raises.
    const data = content === undefined ? null : JSON.parse(JSON.stringify(content))
    const copies = buffers?.length ? Array.from(buffers, to_array_buffer) : undefined
    this.trigger_event(this.trait_prefix ? new WidgetEvent("data_event", data, copies) : new DataEvent(data, copies))
  }

  protected override _dispatch_esm_event(event: ESMEvent): void {
    const {data, buffers} = event
    const msg = {content: data as any, buffers: (buffers ?? []).map((b) => new DataView(b)), seen: new Set<unknown>()}
    if (this._pending_msgs === null || msg.content?.kind === COMMAND_RESPONSE) {
      this.deliver([msg], msg)
    } else {
      this._pending_msgs.push(msg)
      this._pending_msgs.splice(0, this._pending_msgs.length - MAX_PENDING_MSGS)
      this.deliver(this._pending_msgs, msg)
    }
    // Last, handlers added through the view aren't guarded and may throw.
    super._dispatch_esm_event(event)
  }

  deliver(msgs: PendingMsg[] = this._pending_msgs ?? [], latest?: PendingMsg): void {
    for (const msg of [...msgs]) {
      const {content, buffers, seen} = msg
      // Tracked by owner, a handler it adds later must not get old messages.
      const handlers = [...this.handlers["msg:custom"]].filter(({owner}) => {
        return !seen.has(owner) && (msg === latest || (this._early_views?.has(owner) ?? true))
      })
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

  release(view: AnyWidgetComponentView): void {
    this.deliver()
    this._early_views ??= new Set(this._event_views)
    this._early_views.delete(view)
    if (this._early_views.size === 0) {
      this._pending_msgs = null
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
    // Inside a change:<name> handler the rest of the update may still be missing.
    if (this._change_queued && this._handler_depth === 0) {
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
    // Bokeh connects a function only once, even if several owners register it.
    const slot = (...args: any[]) => {
      this._handler_depth += 1
      try {
        cb(...args)
      } finally {
        this._handler_depth -= 1
      }
    }
    super.watch(view, prop, slot, force)
    const watcher = this._esm_watchers.get(prop)?.find(({orig}) => orig === slot)
    if (watcher == null) {
      return
    }
    watcher.orig = cb
    if (view != null && this.children.includes(prop)) {
      // The view calls child handlers itself, before the next render cleans up their elements.
      watcher.signal.disconnect(watcher.cb)
    }
  }

  protected override _render_module(): Promise<any> {
    return ANYWIDGET_RENDER_MODULE
  }

  _abort_initialize(): void {
    this.remove_owner(null)
    this._init_controller?.abort()
  }

  // Views go first, they may use what `initialize` set up.
  _teardown(): void {
    for (const view of this._event_views) {
      (view as AnyWidgetComponentView)._teardown_render()
    }
    this._abort_initialize()
    this.initialized = null
  }

  override async recompile(): Promise<void> {
    this._teardown()
    this.render_module = null
    this._pending_msgs = []
    this._early_views = null
    return super.recompile()
  }

  protected override _run_initializer(initialize: (props: any) => any): void {
    if (this._destroyed) {
      return
    }
    this._teardown()
    const {signal} = this._init_controller = new AbortController()
    const fail = () => {
      if (!signal.aborted) {
        this._pending_msgs = null
        this._abort_initialize()
      }
    }
    let out: any
    try {
      out = initialize({model: new AnyWidgetModelAdapter(this, signal), signal, experimental: this.experimental})
    } catch (e) {
      fail()
      throw e
    }
    if (out instanceof Promise) {
      this.initialized = out.then((cleanup) => {
        cleanup_on_abort(signal, cleanup)
        return true
      }, (e) => {
        fail()
        console.error(`Could not initialize module due to error: ${e}`)
        return false
      })
    } else {
      cleanup_on_abort(signal, out)
    }
  }

  override destroy(): void {
    this._destroyed = true
    this._teardown()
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
