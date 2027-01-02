import type {BokehEvent, BokehEventMap, DocumentEventType} from "@bokehjs/core/bokeh_events"
import type {CSSStyles} from "@bokehjs/core/css"
import type {Document} from "@bokehjs/document/document"
import {LayoutDOMView} from "@bokehjs/models/layouts/layout_dom"
import type {LayoutDOM} from "@bokehjs/models/layouts/layout_dom"
import type {DOMBoxSizing, UIElement, UIElementView} from "@bokehjs/models/ui/ui_element"

import type {ReactiveESM, ReactiveESMView} from "./reactive_esm"

const layout_keys = [
  "sizing_mode", "width", "height", "min_width", "max_width", "min_height", "max_height",
  "margin", "align", "aspect_ratio", "width_policy", "height_policy",
] as const

export type ComponentLayout = Readonly<Pick<LayoutDOM, typeof layout_keys[number]>>
export type ChildOptions = {direction?: "row" | "column", style?: CSSStyles, root?: boolean}
export type Unsubscribe = () => void

export interface ChildHandle {
  readonly id: string
  readonly kind: string
  readonly layout: ComponentLayout
  get<T = unknown>(name: string): T
}

export interface ComponentModel<Output = HTMLElement> {
  readonly id: string
  readonly kind: string
  readonly constants: Readonly<Record<string, unknown>>
  readonly tags: readonly unknown[]
  get<T = unknown>(name: string): T
  set(values: Record<string, unknown>, options?: {sync?: boolean}): void
  children(name: string): ChildHandle[]
  render_children(name: string, options?: ChildOptions): Output | Output[] | undefined
  on(event: string | string[], callback: (...args: any[]) => void): Unsubscribe
  send_event(name: string, event: Event): void
  send_msg(data: unknown): void
}

export interface ReactComponentModel<Output> extends ComponentModel<Output> {
  useState<T>(path: string): [T, (next: T | ((current: T) => T)) => void]
}

export interface AnyWidgetModel extends Omit<ComponentModel, "set"> {
  set(name: string, value: unknown): void
  save_changes(): void
}

export type ChildPlacement = {parent: ComponentHost<unknown> | null, root: boolean}

export interface ComponentHost<Output = HTMLElement> {
  readonly model: ComponentModel<Output> | AnyWidgetModel | ChildHandle
  readonly parent: ComponentHost<unknown> | null
  readonly root: ComponentHost<unknown>
  readonly is_root: boolean
  readonly is_document_root: boolean
  readonly dev: boolean
  readonly host_el: HTMLElement
  readonly content_el: HTMLElement
  readonly style_root: ShadowRoot | HTMLHeadElement
  readonly shares_style_root: boolean
  readonly overlay_root: HTMLElement
  readonly page_el: HTMLElement | ShadowRoot
  readonly emotion_cache: unknown
  readonly layout: ComponentLayout
  readonly document: Document | null
  on<T extends DocumentEventType>(event: T, callback: (event: BokehEventMap[T]) => void): Unsubscribe
  invalidate_layout(): void
  has_child(host: ComponentHost<unknown>): boolean
  children(name: string): ChildHandle[]
  render_children(name: string, options?: ChildOptions): Output | Output[] | undefined
  child_elements(name?: string): HTMLElement[]
  children_ready(): boolean
  on_children_change(callback: () => void): Unsubscribe
}

export function layout(model: LayoutDOM): ComponentLayout {
  return Object.fromEntries(layout_keys.map(key => [key, model[key]])) as ComponentLayout
}

export function resolve_property(model: UIElement, path: string) {
  const parts = path.split(".")
  const data = (model as ReactiveESM).data
  let target: any = path !== "tags" && data?.properties?.[parts[0]] != null ? data : model
  const name = parts.pop()!
  for (const part of parts) {
    const prop = target?.properties?.[part]
    target = prop == null ? target?.[part] : prop.is_unset ? undefined : prop.get_value()
  }
  return {target, name}
}

export function get_property(model: UIElement, path: string) {
  const {target, name} = resolve_property(model, path)
  const prop = target?.properties?.[name]
  return prop == null ? target?.[name] : prop.is_unset ? undefined : prop.get_value()
}

export function handle(model: UIElement): ChildHandle {
  const child = model as ReactiveESM
  return {
    id: child.id,
    kind: child.class_name ?? child.type,
    get layout() { return layout(child) },
    get: (name) => get_property(child, name),
  }
}

export function flex_style(sizing: DOMBoxSizing, direction: "row" | "column"): CSSStyles {
  const row = direction === "row"
  const along = row ? sizing.width_policy : sizing.height_policy
  const across = row ? sizing.height_policy : sizing.width_policy
  const size = row ? sizing.width : sizing.height
  const basis = typeof size === "number" ? `${size}px` : size ?? "auto"
  const flex = along === "max" ? "1 0 0px" : along === "fit" ? "1 1 auto" : along === "min" ? "0 1 auto" : `0 0 ${basis}`
  const align_self = across === "max" ? "stretch" : row ? sizing.valign : sizing.halign
  const style: CSSStyles = {flex, align_self}
  if (across === "max") { style[row ? "height" : "width"] = "auto" }
  return style
}

const child_options = new WeakMap<UIElementView, ChildOptions>()

export function size_child(view: UIElementView, options: ChildOptions): void {
  // The parent is not laid out again when a component resizes itself or any
  // child changes its alignment.
  if (!child_options.has(view) && view instanceof LayoutDOMView) {
    const {width, height, width_policy, height_policy, sizing_mode, align} = view.model.properties
    view.on_change([width, height, width_policy, height_policy, sizing_mode, align], () => {
      apply_size(view, child_options.get(view)!)
    })
  }
  child_options.set(view, options)
  apply_size(view, options)
}

function apply_size(view: UIElementView, {direction, style}: ChildOptions): void {
  if (direction != null) {
    view.parent_style.replace(":host", flex_style(view.box_sizing(), direction))
    if (style != null) { view.parent_style.append(":host", style) }
  } else if (style != null) {
    view.parent_style.replace(":host", style)
  } else {
    view.parent_style.clear()
  }
}

// Documents have no off_event. Share one listener per event, not one per mount.
type Listener = (event: BokehEvent) => void
const listeners = new WeakMap<Document, Map<DocumentEventType, Set<Listener>>>()
const hosts = new WeakMap<LayoutDOMView, ViewHost>()
const subscriptions = new WeakMap<LayoutDOMView, Set<Unsubscribe>>()

// Ends what a component subscribed to through its host and its host's parents.
export function release_subscriptions(view: LayoutDOMView): void {
  subscriptions.get(view)?.forEach(stop => stop())
}

const unscoped = new WeakMap<object, ComponentHost<unknown>>()

function raw_host<T extends ComponentHost<unknown> | null>(host: T): T {
  return host == null ? host : (unscoped.get(host) ?? host) as T
}

export function same_host(a: ComponentHost<unknown> | null, b: ComponentHost<unknown> | null): boolean {
  const [first, second] = [raw_host(a), raw_host(b)]
  return first === second || (first instanceof ViewHost && second instanceof ViewHost && first.same_view(second))
}

// Lets a component use another one's host, with subscriptions of its own.
export function subscriber_host(shared: ComponentHost<unknown>, track: (stop: Unsubscribe) => Unsubscribe): ComponentHost<unknown> {
  // Going through another component's proxy would end these subscriptions with its own.
  const host = raw_host(shared)
  const related = new Map<unknown, ComponentHost<unknown>>()
  const proxy = new Proxy(host, {
    get(target, name) {
      const value = Reflect.get(target, name, target)
      if (name === "on" || name === "on_children_change") {
        return (...args: unknown[]) => track(value.apply(target, args))
      }
      if ((name === "parent" || name === "root") && value != null) {
        if (value === target) { return proxy }
        if (!related.has(value)) { related.set(value, subscriber_host(value, track)) }
        return related.get(value)
      }
      return typeof value === "function" ? value.bind(target) : value
    },
  })
  unscoped.set(proxy, host)
  return proxy
}

export function component_host(view: LayoutDOMView): ViewHost {
  let host = hosts.get(view)
  if (host == null) {
    host = new ViewHost(view)
    hosts.set(view, host)
  }
  return host
}

function is_component(view: LayoutDOMView): view is ReactiveESMView {
  return "host_model" in view
}

type HostState = {options?: Map<string, ChildOptions>}

class ViewHost implements ComponentHost<unknown> {
  readonly #view: LayoutDOMView
  readonly #subscriber: LayoutDOMView
  readonly #state: HostState
  #parent?: ViewHost
  #hosted_parent?: ComponentHost<unknown>

  // A component reaches its parents through hosts that subscribe on its own
  // behalf, and share their state with the host the parent itself uses.
  constructor(view: LayoutDOMView, subscriber: LayoutDOMView = view, state: HostState = {}) {
    this.#view = view
    this.#subscriber = subscriber
    this.#state = state
  }

  #subscribe(stop: Unsubscribe): Unsubscribe {
    let active = subscriptions.get(this.#subscriber)
    if (active == null) {
      active = new Set()
      subscriptions.set(this.#subscriber, active)
    }
    const unsubscribe = () => {
      active.delete(unsubscribe)
      stop()
    }
    active.add(unsubscribe)
    return unsubscribe
  }

  get model(): ComponentHost<unknown>["model"] {
    const view = this.#view
    return is_component(view) ? view.host_model : handle(view.model)
  }

  get #placement() {
    const {parent, model} = this.#view
    return parent instanceof LayoutDOMView && is_component(parent) ? parent.child_placement?.(model.id, this.#view) : undefined
  }

  get parent(): ComponentHost<unknown> | null {
    const placement = this.#placement
    const {parent} = this.#view
    const target = placement != null ? placement.parent : parent instanceof LayoutDOMView ? component_host(parent) : null
    if (target == null) {
      return null
    }
    if (!(target instanceof ViewHost)) {
      if (!same_host(this.#hosted_parent ?? null, target)) {
        this.#hosted_parent = subscriber_host(target, stop => this.#subscribe(stop))
      }
      return this.#hosted_parent!
    }
    if (this.#parent == null || this.#parent.#view !== target.#view) {
      this.#parent = new ViewHost(target.#view, this.#subscriber, target.#state)
    }
    return this.#parent
  }

  get root(): ComponentHost<unknown> {
    return this.parent?.root ?? this
  }

  get #owner() { return this.#placement?.root ? this.#view.parent! : this.#view }
  get is_root() { return this.#owner.is_root }
  get is_document_root() {
    const owner = this.#owner
    return owner.is_root && !!this.document?.roots().includes(owner.model)
  }
  get dev() { return is_component(this.#view) && this.#view.model.dev }
  get host_el() { return this.#view.el }
  get content_el() { return is_component(this.#view) ? this.#view.content_el : this.host_el }
  get overlay_root() { return this.content_el }
  get style_root() { return is_component(this.#view) ? this.#view.style_root : this.#view.shadow_el }
  get shares_style_root() { return this.style_root !== this.#view.shadow_el }
  get emotion_cache() { return is_component(this.#view) ? this.#view.emotion_cache : null }
  get layout() { return layout(this.#view.model) }
  get document() { return this.#view.model.document }

  get page_el(): HTMLElement | ShadowRoot {
    const view = this.#view
    if (is_component(view) && (view.model.class_name === "Page" || view.model.data.esm_constants?.session_theme_owner)) {
      return this.style_root instanceof ShadowRoot && !this.shares_style_root ? this.style_root : this.content_el
    }
    return this.parent?.page_el ?? (is_component(view) ? this.content_el : view.shadow_el)
  }

  on<T extends DocumentEventType>(event: T, callback: (event: BokehEventMap[T]) => void): Unsubscribe {
    const doc = this.document
    if (doc == null || this.#subscriber.is_destroyed) {
      return () => {}
    }
    let events = listeners.get(doc)
    if (events == null) {
      events = new Map()
      listeners.set(doc, events)
    }
    const callbacks = events.get(event) ?? new Set<Listener>()
    if (!events.has(event)) {
      events.set(event, callbacks)
      doc.on_event(event, (_, value) => callbacks.forEach(cb => cb(value)))
    }
    // Components of one class may pass the same function.
    const listener: Listener = (value) => callback(value as BokehEventMap[T])
    callbacks.add(listener)
    return this.#subscribe(() => callbacks.delete(listener))
  }

  invalidate_layout(): void { this.#view.invalidate_layout() }

  get #hosted() { return is_component(this.#view) ? this.#view.hosted_children : undefined }

  // Each component that subscribes through a view has its own host for it.
  same_view(host: ViewHost): boolean { return this.#view === host.#view }

  has_child(host: ComponentHost<unknown>): boolean {
    if (this.#hosted != null) { return this.#hosted.has_child(host) }
    const child = raw_host(host)
    return child instanceof ViewHost && this.#view.child_views.includes(child.#view)
  }

  #models(name?: string): UIElement[] {
    const view = this.#view
    if (name == null) {
      return view.child_models
    }
    if (!is_component(view) || !view.model.children.includes(name)) {
      return []
    }
    const value = view.model.data[name]
    return value == null ? [] : Array.isArray(value) ? value : [value]
  }

  children(name: string): ChildHandle[] {
    return this.#models(name).map(handle)
  }

  child_elements(name?: string): HTMLElement[] {
    if (this.#hosted != null) { return this.#hosted.child_elements(name) }
    const view = this.#view
    if (name == null) {
      return view.child_views.map(child => child.el)
    }
    if (!is_component(view)) {
      return []
    }
    const elements = []
    for (const model of this.#models(name)) {
      const child = view.get_child_view(model)
      if (child != null) {
        elements.push(child.el)
      }
    }
    return elements
  }

  children_ready(): boolean {
    if (this.#hosted != null) { return this.#hosted.children_ready() }
    const view = this.#view
    return !view.is_destroyed && view.child_views.length === view.child_models.length
  }

  on_children_change(callback: () => void): Unsubscribe {
    if (this.#subscriber.is_destroyed) {
      return () => {}
    }
    const listener = () => callback()
    if (this.#hosted != null) { return this.#subscribe(this.#hosted.on_children_change(listener)) }
    const view = this.#view
    if (is_component(view)) {
      const callbacks = view.child_changes ??= new Set()
      callbacks.add(listener)
      return this.#subscribe(() => callbacks.delete(listener))
    }
    const signal = "children" in view.model.properties ? view.model.property("children").change : view.model.change
    signal.connect(listener)
    return this.#subscribe(() => signal.disconnect(listener))
  }

  #size(name: string, options: ChildOptions): void {
    const view = this.#view as ReactiveESMView
    for (const model of this.#models(name)) {
      const child = view.get_child_view(model)
      if (child != null) {
        size_child(child, options)
      }
    }
  }

  render_children(name: string, options: ChildOptions = {}): unknown {
    if (this.#hosted != null) { return this.#hosted.render_children(name, options) }
    const view = this.#view
    if (!is_component(view)) {
      return undefined
    }
    const rendered = view.host_model.get_child(name)
    if (options.direction != null || options.style != null) {
      this.#state.options ??= new Map()
      this.#state.options.set(name, options)
      this.#size(name, options)
    } else if (this.#state.options?.delete(name) === true) {
      this.#size(name, options)
    }
    return rendered
  }

  update_layout(): void {
    this.#state.options?.forEach((options, name) => this.#size(name, options))
  }
}
