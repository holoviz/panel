import type * as p from "@bokehjs/core/properties"
import type {Transform} from "sucrase"

import type {ESMEvent} from "./reactive_esm"
import {DataEvent, ReactiveESM, ReactiveESMView} from "./reactive_esm"

type BinaryBuffer = ArrayBuffer | ArrayBufferView
type Handler<T = (...args: any[]) => void> = {owner: unknown, cb: T}
type PendingMsg = {content: unknown, buffers: DataView[], seen: Set<Handler>}
type InvokeOptions = {buffers?: BinaryBuffer[], signal?: AbortSignal}

const MAX_PENDING_MSGS = 64

function to_array_buffer(buf: BinaryBuffer): ArrayBuffer {
  if (buf instanceof ArrayBuffer) {
    return buf
  }
  const {byteOffset, byteLength, buffer} = buf
  return byteOffset === 0 && byteLength === buffer.byteLength && buffer instanceof ArrayBuffer
    ? buffer
    : new Uint8Array(new Uint8Array(buffer, byteOffset, byteLength)).buffer
}

function to_data_view(buf: BinaryBuffer): DataView {
  return buf instanceof DataView ? buf : buf instanceof ArrayBuffer ? new DataView(buf) : new DataView(buf.buffer, buf.byteOffset, buf.byteLength)
}

function attach_cleanup(signal: AbortSignal, fn: unknown, ...args: unknown[]): void {
  if (typeof fn !== "function") {
    return
  }
  const run = () => { void Promise.resolve().then(() => fn(...args)).catch((e) => console.warn("[AnyWidgetComponent] error during cleanup:", e)) }
  if (signal.aborted) { run() } else { signal.addEventListener("abort", run, {once: true}) }
}

function remove_handlers<T>(set: Set<Handler<T>>, owner: unknown, cb?: T): void {
  for (const entry of set) {
    if (entry.owner === owner && (cb == null || entry.cb === cb)) { set.delete(entry) }
  }
}

function invoke(model: AnyWidgetComponent, name: string, msg?: unknown, options: InvokeOptions = {}): Promise<[unknown, DataView[]]> {
  const id = typeof crypto !== "undefined" && typeof crypto.randomUUID === "function"
    ? crypto.randomUUID() : `${Date.now().toString(36)}-${Math.random().toString(36).slice(2)}`
  const signal = options.signal ?? AbortSignal.timeout(3000)
  return new Promise((resolve, reject) => {
    if (signal.aborted) { reject(signal.reason); return }
    const on_abort = () => { model._msg_handlers.delete(entry); reject(signal.reason) }
    const entry: Handler<(data: any, buffers: DataView[]) => void> = {
      owner: null,
      cb: (data, buffers) => {
        if (data == null || typeof data !== "object" || data.id !== id || data.kind !== "anywidget-command-response") { return }
        signal.removeEventListener("abort", on_abort)
        model._msg_handlers.delete(entry)
        if ("error" in data && data.error !== undefined) { reject(new Error(String(data.error))) } else { resolve([data.response, buffers]) }
      },
    }
    entry.owner = entry
    signal.addEventListener("abort", on_abort, {once: true})
    model._msg_handlers.add(entry)
    const wire = options.buffers != null && options.buffers.length > 0 ? Array.from(options.buffers, to_array_buffer) : undefined
    model.trigger_event(new DataEvent({id, kind: "anywidget-command", name, msg}, wire))
  })
}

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
    const prev = this.model._change_state
    if (prev === "idle") { this.model._change_state = "batch" }
    try {
      this._apply_changes()
    } finally {
      if (prev === "idle") {
        const dirty = this.model._change_state === "dirty"
        this.model._change_state = "idle"
        if (dirty) { this.model._notify_change(true) }
      }
    }
  }

  _apply_changes() {
    this.model.setv(this.model_changes)
    this.model_changes = {}
    const grouped = new Map<any, Record<string, any>>()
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
      const finalKey = propPath[propPath.length - 1]
      if (targetModel && targetModel.attributes && finalKey in targetModel.attributes) {
        const updates = grouped.get(targetModel) ?? {}
        updates[finalKey] = this.data_changes[key]
        grouped.set(targetModel, updates)
      } else {
        console.warn(`Skipping '${key}': Final property '${finalKey}' not found.`)
      }
    }
    this.data_changes = {}
    for (const [targetModel, updates] of grouped) { targetModel.setv(updates) }
  }

  send(content: unknown, callbacks?: any, buffers?: BinaryBuffer[]): void {
    const raw = buffers ?? (callbacks != null && typeof callbacks === "object" && "buffers" in callbacks ? callbacks.buffers : undefined)
    const wire = raw != null && raw.length > 0 ? Array.from(raw as BinaryBuffer[], to_array_buffer) : undefined
    this.model.trigger_event(new DataEvent(content, wire))
  }

  on(event: string, cb: (...args: any[]) => void) {
    for (const name of event.trim().split(/\s+/)) {
      if (name === "change") {
        this.model._change_handlers.add({owner: this.view, cb})
      } else if (name.startsWith("change:")) {
        this.model.watch(this.view, name.slice("change:".length), cb)
      } else if (name === "msg:custom") {
        this.model._msg_handlers.add({owner: this.view, cb})
      } else if (name !== "") {
        console.error(`Event of type '${name}' not recognized.`)
      }
    }
  }

  off(event?: string | null, cb?: (...args: any[]) => void) {
    if (event == null || event === "") {
      this.model.disconnect_watchers(this.view, cb)
      this.model._clear_handlers(this.view, cb)
      return
    }
    for (const name of event.trim().split(/\s+/)) {
      if (name === "change") {
        remove_handlers(this.model._change_handlers, this.view, cb)
      } else if (name.startsWith("change:")) {
        this.model.unwatch(this.view, name.slice("change:".length), cb)
      } else if (name === "msg:custom") {
        remove_handlers(this.model._msg_handlers, this.view, cb)
      } else if (name !== "") {
        console.error(`Event of type '${name}' not recognized.`)
      }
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
    const child_model = this.model.data[name]
    if (Array.isArray(child_model)) {
      const subchildren = []
      for (const subchild of child_model) {
        const subview = this.view.get_child_view(subchild)
        if (subview) {
          subchildren.push(subview.el)
        }
      }
      return subchildren
    } else {
      return this.view.get_child_view(child_model)?.el
    }
  }

}

function render_anywidget(view: AnyWidgetComponentView): Promise<void> | void {
  if (view.is_destroyed) { return }
  view._render_controller?.abort()
  const controller = new AbortController()
  view._render_controller = controller
  const init_sig = view.model._init_controller?.signal
  const signal = init_sig != null ? AbortSignal.any([init_sig, controller.signal]) : controller.signal
  const props = {view, model: view.adapter, data: view.model.data, el: view.container, signal, experimental: view.model._experimental}
  return Promise.resolve(view.render_fn!(props)).then((cleanup: unknown) => {
    attach_cleanup(signal, cleanup, {model: view.adapter, el: view.container})
    if (!signal.aborted && !view.is_destroyed) {
      view.model._replay_pending_msgs(view, true)
      view.after_rendered()
    }
  })
}

const ANYWIDGET_RENDER_MODULE = Promise.resolve({default: {render: render_anywidget}})

export class AnyWidgetComponentView extends ReactiveESMView {
  declare model: AnyWidgetComponent
  adapter: AnyWidgetAdapter
  _render_controller: AbortController | null = null

  override initialize(): void {
    super.initialize()
    this.adapter = new AnyWidgetAdapter(this)
  }

  override render_esm(): void {
    this._render_controller?.abort()
    this._render_controller = null
    this.model._clear_handlers(this)
    super.render_esm()
  }

  override disconnect_signals(): void {
    this.model._clear_handlers(this)
    super.disconnect_signals()
  }

  override remove(): void {
    this._render_controller?.abort()
    this._render_controller = null
    super.remove()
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
  _msg_handlers: Set<Handler<(content: unknown, buffers: DataView[]) => void>> = new Set()
  _change_handlers: Set<Handler<() => void>> = new Set()
  _pending_msgs: PendingMsg[] | null = []
  _change_state: "idle" | "batch" | "dirty" | "queued" = "idle"
  _destroyed: boolean = false
  _init_controller: AbortController | null = null
  _experimental = {invoke: (name: string, msg?: unknown, options?: InvokeOptions) => invoke(this, name, msg, options)}

  constructor(attrs?: Partial<AnyWidgetComponent.Attrs>) {
    super(attrs)
  }

  override connect_signals(): void {
    super.connect_signals()
    this.connect(this.change, () => this._notify_change())
    this.connect(this.data.change, () => this._notify_change())
  }

  protected override _dispatch_esm_event(event: ESMEvent): void {
    if (this._destroyed) { return }
    const buffers = event.buffers != null ? event.buffers.map(to_data_view) : []
    const seen = new Set<Handler>()
    for (const entry of [...this._msg_handlers]) { seen.add(entry); entry.cb(event.data, buffers) }
    if (this._pending_msgs !== null) {
      if (this._pending_msgs.length >= MAX_PENDING_MSGS) { this._pending_msgs.shift() }
      this._pending_msgs.push({content: event.data, buffers, seen})
    }
  }

  _replay_pending_msgs(owner: AnyWidgetComponentView | null, drop: boolean = false): void {
    const pending = this._pending_msgs
    if (pending === null) { return }
    if (drop) { this._pending_msgs = null }
    for (const msg of pending) {
      for (const entry of [...this._msg_handlers]) {
        if (entry.owner === owner && !msg.seen.has(entry)) { msg.seen.add(entry); entry.cb(msg.content, msg.buffers) }
      }
    }
  }

  _notify_change(flush: boolean = false): void {
    if (this._destroyed || this._change_handlers.size === 0) { return }
    if (flush) {
      for (const entry of [...this._change_handlers]) { entry.cb() }
    } else if (this._change_state === "batch" || this._change_state === "dirty") {
      this._change_state = "dirty"
    } else if (this._change_state === "idle") {
      this._change_state = "queued"
      queueMicrotask(() => { this._change_state = "idle"; this._notify_change(true) })
    }
  }

  _clear_handlers(owner: AnyWidgetComponentView | null, cb?: (...args: any[]) => void): void {
    remove_handlers(this._msg_handlers, owner, cb)
    remove_handlers(this._change_handlers, owner, cb)
  }

  protected override _render_module(): Promise<any> {
    return ANYWIDGET_RENDER_MODULE
  }

  protected override _run_initializer(initialize: (props: any) => any): Promise<void> {
    this._init_controller?.abort()
    this.disconnect_watchers(null)
    this._clear_handlers(null)
    const controller = new AbortController()
    this._init_controller = controller
    const adapter = new AnyWidgetModelAdapter(this)
    return Promise.resolve(initialize({model: adapter, signal: controller.signal, experimental: this._experimental})).then((cleanup: unknown) => {
      attach_cleanup(controller.signal, cleanup, {model: adapter})
      if (!controller.signal.aborted && !this._destroyed) { this._replay_pending_msgs(null) }
    })
  }

  override destroy(): void {
    this._destroyed = true
    this._init_controller?.abort()
    this._init_controller = null
    this.disconnect_watchers(null)
    this._msg_handlers.clear()
    this._change_handlers.clear()
    this._pending_msgs = null
    super.destroy()
  }

  static override __module__ = "panel.models.esm"

  static {
    this.prototype.default_view = AnyWidgetComponentView
  }
}
