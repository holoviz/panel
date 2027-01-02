import type {CSSStyles} from "@bokehjs/core/css"
import {Column} from "@bokehjs/models/layouts/column"
import {Row} from "@bokehjs/models/layouts/row"
import {build_view} from "@bokehjs/core/build_views"
import {is_equal} from "@bokehjs/core/util/eq"
import {InlineStyleSheet, StyleSheet} from "@bokehjs/models/dom/stylesheets"
import type {LayoutDOM} from "@bokehjs/models/layouts/layout_dom"
import type {UIElementView} from "@bokehjs/models/ui/ui_element"

import {Column as PanelColumn, SCROLL_CLASSES} from "./column"
import html_css from "styles/models/html.css"
import {HTML, TEX_DELIMITERS, decorate, html_decode, run_scripts, update_blocks} from "./html"
import type {Block} from "./html"
import {HostStyles, has_import, style_box} from "./host_styles"
import {await_resources} from "./resources"
import {ReactiveHTML} from "./reactive_html"
import {handle, layout, same_host, size_child, subscriber_host} from "./component_host"
import type {ChildOptions, ChildPlacement, ComponentHost, Unsubscribe} from "./component_host"
import type {ReactComponent as ReactModel, ReactComponentView, ReactLibs} from "./react_component"
import {ReactiveESM, ReactiveESMView, css_class_name, lifecycle_handlers, model_getter, model_setter} from "./reactive_esm"
import type {ProxyTarget} from "./reactive_esm"

type Host = ComponentHost<unknown>
type Slot = {key: string, model: LayoutDOM}
type NodeProps = {model: LayoutDOM, parent: Children, slot: string, options: ChildOptions}
type ReactClass = typeof ReactModel

// A model may appear in multiple parents, properties or positions in one list.
function slots(name: string, value: LayoutDOM | LayoutDOM[] | null): Slot[] {
  const counts = new Map<LayoutDOM, number>()
  const models = value == null ? [] : Array.isArray(value) ? value : [value]
  return models.map(model => {
    const index = counts.get(model) ?? 0
    counts.set(model, index + 1)
    return {key: `${name}:${model.id}:${index}`, model}
  })
}

function is_flex(model: LayoutDOM): model is ReactiveHTML {
  return model instanceof ReactiveHTML && model.nodes[0] === "flexbox" && "flex_direction" in model.data.properties
}

function native(model: LayoutDOM): boolean {
  if (model instanceof HTML && model.constructor === HTML) {
    const {events, disable_math, text} = model
    return Object.keys(events).length === 0 && (disable_math || !TEX_DELIMITERS.test(text))
  }
  if (model instanceof PanelColumn) {
    return model.constructor === PanelColumn && !model.css_classes.some(cls => SCROLL_CLASSES.includes(cls)) && !model.view_latest &&
      model.auto_scroll_limit === 0 && model.scroll_button_threshold === 0 && model.scroll_position === 0 && model.scroll_index == null
  }
  return model.constructor === Row || model.constructor === Column || is_flex(model)
}

class Children {
  host: Host
  elements = new Map<string, HTMLElement>()
  // The slots the component was last rendered for, and those it uses.
  committed = new Set<string>()
  placed = new Set<string>()
  listeners = new Set<() => void>()
  snapshot: HTMLElement[] = []
  rendered = new Map<string, {slots: Slot[], options: ChildOptions, output: any}>()
  portals?: Map<string, {el: HTMLElement, options: ChildOptions}>
  finish_update?: () => void
  refresh?: () => void

  constructor(readonly renderer: HostRenderer, readonly model: LayoutDOM) {}

  list(name?: string): Slot[] {
    const {model} = this
    if (name == null && (model instanceof Row || model instanceof Column)) {
      return slots("children", model.children as LayoutDOM[])
    }
    if (name == null && is_flex(model)) {
      return slots("flex-item", ((model.children instanceof Map ? model.children.get("flex-item") : model.children["flex-item"]) ?? []) as LayoutDOM[])
    }
    if (!(model instanceof ReactiveESM)) { return [] }
    const names: string[] = name == null ? model.children : model.children.includes(name) ? [name] : []
    return names.flatMap(key => slots(key, model.data[key]))
  }

  commit(): void { this.committed = new Set(this.list().map(({key}) => key)) }

  placement(options: ChildOptions): ChildPlacement {
    const root = this === this.renderer.children && options.root === true
    return {parent: root ? this.host.parent : this.host, root}
  }

  has_child(host: Host): boolean { return same_host(host.parent, this.host) }

  child_elements(name?: string): HTMLElement[] {
    return this.list(name).flatMap(({key}) => this.elements.get(key) ?? [])
  }

  // A component that renders through portals may not use all of those it gets.
  private is_placed(key: string): boolean {
    const portal = this.portals?.get(key)
    return portal == null ? this.placed.has(key) : on_page(portal.el, this.host)
  }

  children_ready(): boolean {
    return this.list().every(({key}) => this.elements.has(key) || (this.committed.has(key) && !this.is_placed(key)))
  }

  on_children_change(callback: () => void): () => void {
    if (this.listeners.size === 0) { this.snapshot = this.child_elements() }
    // Components of one class may pass the same function.
    const listener = () => callback()
    this.listeners.add(listener)
    return () => this.listeners.delete(listener)
  }

  notify(): void {
    if (this.listeners.size === 0 || !this.children_ready()) { return }
    const elements = this.child_elements()
    if (elements.length === this.snapshot.length && elements.every((el, i) => el === this.snapshot[i])) { return }
    this.snapshot = elements
    this.listeners.forEach(cb => cb())
  }

  node({key, model}: Slot, options: ChildOptions): any {
    const {libs, Node} = this.renderer
    return libs.React.createElement(Node, {key, id: model.id, slot: key, parent: this, model, options})
  }

  portal(key: string) {
    let target = this.portals!.get(key)
    if (target == null) {
      const el = document.createElement("div")
      el.style.display = "contents"
      target = {el, options: {}}
      this.portals!.set(key, target)
    }
    return target
  }

  render_children(name: string, requested: ChildOptions = {}): any {
    const {model} = this
    if (!(model instanceof ReactiveESM) || !model.children.includes(name)) { return undefined }
    const options = {...requested, ...requested.style != null ? {style: {...requested.style}} : {}}
    const slots = this.list(name)
    const previous = this.rendered.get(name)
    // Effects depend on the children, so they must only change when the children do.
    if (previous != null && is_equal(previous.options, options) && previous.slots.length === slots.length &&
        slots.every(({key, model}, i) => key === previous.slots[i].key && model === previous.slots[i].model)) {
      return previous.output
    }
    const nodes = slots.map(slot => {
      if (this.portals == null) { return this.node(slot, options) }
      const portal = this.portal(slot.key)
      if (!is_equal(portal.options, options)) {
        portal.options = options
        this.refresh?.()
      }
      return portal.el
    })
    const output = Array.isArray(model.data[name]) ? nodes : nodes[0]
    if (this.portals == null) { this.rendered.set(name, {slots, options, output}) }
    return output
  }
}

class Placement extends Children {
  el: HTMLElement
  content?: HTMLElement
  styles: Record<string, string> = {}
  on_layout?: () => void
  removed = false
  // Whether a component that renders through portals has chosen its children.
  settled = false
  readonly subscriptions = new Set<Unsubscribe>()

  track(stop: Unsubscribe): Unsubscribe {
    if (this.removed) {
      stop()
      return () => {}
    }
    const unsubscribe = () => {
      this.subscriptions.delete(unsubscribe)
      stop()
    }
    this.subscriptions.add(unsubscribe)
    return unsubscribe
  }

  constructor(renderer: HostRenderer, model: LayoutDOM, placement: ChildPlacement) {
    super(renderer, model)
    const entry = this
    const root = renderer.view.host
    const {parent} = placement
    const host: Host = {
      parent, shares_style_root: true,
      get root() { return parent?.root ?? this },
      get is_root() { return placement.root && root.is_root },
      get is_document_root() { return placement.root && root.is_document_root },
      model: handle(model), dev: model instanceof ReactiveESM && model.dev,
      get host_el() { return entry.el },
      get content_el() { return entry.content ?? entry.el },
      get overlay_root() { return this.content_el },
      get style_root() { return root.style_root },
      get emotion_cache() { return root.emotion_cache },
      get layout() { return layout(model) },
      get document() { return model.document },
      get page_el() {
        if (model instanceof ReactiveESM && (model.class_name === "Page" || model.data.esm_constants?.session_theme_owner)) {
          return this.content_el
        }
        return placement.parent?.page_el ?? this.content_el
      },
      on: (event, cb) => root.on(event, cb),
      invalidate_layout: () => root.invalidate_layout(),
      has_child: child => this.has_child(child),
      children: name => this.list(name).map(({model}) => handle(model)),
      child_elements: name => this.child_elements(name),
      children_ready: () => this.children_ready(),
      on_children_change: cb => this.on_children_change(cb),
      render_children: (name, options) => this.render_children(name, options),
    }
    this.host = subscriber_host(host, stop => this.track(stop))
  }
}

class ComponentTarget implements ProxyTarget {
  accessed_properties: string[] = []
  accessed_children: string[] = []
  _proxy_methods = new Map()
  _lifecycle_handlers = lifecycle_handlers()
  events = new Set<(data: unknown) => void>()

  constructor(readonly model: ReactiveESM, readonly entry: Placement) {}

  get host(): Host { return this.entry.host }

  on_event(cb: (data: unknown) => void): void { this.events.add(cb) }
  remove_on_event(cb: (data: unknown) => void): boolean { return this.events.delete(cb) }
  _dispatch_event(data: unknown): void { this.events.forEach(cb => cb(data)) }
  call(name: string): void { this._lifecycle_handlers.get(name)!.forEach(cb => cb()) }

  clear(): void {
    this.events.clear()
    this.entry.subscriptions.forEach(stop => stop())
    this._lifecycle_handlers.forEach(handlers => handlers.splice(0))
    this.model.disconnect_watchers(this)
  }
}

// Imported rules and styles embedded in markup cannot be scoped to one box.
function needs_shadow_root(model: LayoutDOM): boolean {
  return model instanceof HTML && /(?:<|&lt;|&#0*60;|&#x0*3c;)(?:style|link)\b/i.test(model.text) ||
    model.stylesheets.some(sheet => has_import(sheet instanceof InlineStyleSheet ? sheet.css : typeof sheet === "string" ? sheet : ""))
}

const top_root = (node: Node) => node.getRootNode({composed: true})

// A root can render before its own element is on the page, e.g. in a modal.
function on_page(el: HTMLElement, {style_root}: Host): boolean {
  return el.isConnected || top_root(el) === top_root(style_root)
}

// Moving an element drops the rules that were added through the CSSOM, e.g. by
// emotion. One such rule tells whether a view has been moved.
function mark(sentinel: HTMLStyleElement, view: UIElementView): void {
  if (sentinel.parentNode !== view.shadow_el) { view.shadow_el.append(sentinel) }
  sentinel.sheet?.insertRule(":host {}")
}

export class HostRenderer {
  readonly children: Children
  readonly islands = new Map<UIElementView, ChildPlacement>()
  readonly Root: (props: any) => any
  readonly Node: any
  readonly layout_callbacks = new Set<() => void>()
  readonly sentinels = new Map<UIElementView, HTMLStyleElement>()
  pending = 0
  private resolve?: () => void

  // Keep the original ready promise pending while one commit starts more work.
  begin(): () => void {
    this.pending++
    if (this.resolve == null) {
      this.view.track_mount(new Promise<void>(resolve => { this.resolve = resolve }))
    }
    let done = false
    return () => {
      if (done) { return }
      done = true
      if (--this.pending !== 0) { return }
      queueMicrotask(() => {
        if (this.pending !== 0 || this.resolve == null) { return }
        this.resolve()
        this.resolve = undefined
        if (!this.view.is_destroyed) { this.view.notify_finished() }
      })
    }
  }

  private readonly waiting = new Set<() => void>()

  place_waiting(): void { this.waiting.forEach(check => check()) }

  when_connected(el: HTMLElement, host: Host, run: () => () => void): () => void {
    if (on_page(el, host)) { return run() }
    let stop: (() => void) | undefined
    const check = () => {
      if (!on_page(el, host)) { return }
      cancel()
      stop = run()
    }
    const cancel = () => {
      observer.disconnect()
      this.waiting.delete(check)
    }
    // An observer does not see into shadow roots, and a component may place children outside its own.
    const observer = new MutationObserver(check)
    for (const root of new Set([document, host.style_root.getRootNode(), host.page_el.getRootNode()])) {
      observer.observe(root, {subtree: true, childList: true})
    }
    this.waiting.add(check)
    return () => { cancel(); stop?.() }
  }

  // Any change to the page may move an island, e.g. one a component makes itself.
  private readonly moves = new MutationObserver(() => this.restore_moved())

  watch_moves(view: UIElementView, sentinel: HTMLStyleElement): void {
    if (this.sentinels.size === 0) {
      for (const el of new Set([this.view.shadow_el, this.view.content_el])) {
        this.moves.observe(el, {subtree: true, childList: true})
      }
    }
    this.sentinels.set(view, sentinel)
  }

  unwatch_moves(view: UIElementView): void {
    this.sentinels.delete(view)
    if (this.sentinels.size === 0) { this.moves.disconnect() }
  }

  restore_moved(): void {
    for (const [view, sentinel] of this.sentinels) {
      if (!view.el.isConnected || (sentinel.sheet?.cssRules.length ?? 0) > 0) { continue }
      view.r_after_render()
      mark(sentinel, view)
    }
  }

  constructor(readonly view: ReactComponentView, readonly libs: ReactLibs, ReactComponent: ReactClass, proxy: (target: ProxyTarget) => any) {
    const {React} = libs
    const create = React.createElement
    const renderer = this
    const sheets = new HostStyles(() => this.begin())
    const children = this.children = new Children(this, view.model)
    children.host = view.host
    const portal = libs.createPortal ?? libs.react_dom?.createPortal

    function use_children(entry: Children, rendered = true): number {
      const {model} = entry
      const [version, refresh] = React.useReducer((n: number) => n + 1, 0)
      React.useLayoutEffect(() => {
        if (!(model instanceof ReactiveESM)) { return }
        const signals = model.children.map((name: string) => model.data.property(name).change)
        const update = () => {
          // Keep the root busy until the new portals have committed and started their mounts.
          if (entry.portals != null && model.render_policy !== "manual") { entry.finish_update ??= renderer.begin() }
          refresh()
        }
        for (const signal of signals) { signal.connect(update) }
        return () => {
          for (const signal of signals) { signal.disconnect(update) }
          entry.finish_update?.()
        }
      }, [entry])
      React.useLayoutEffect(() => {
        if (entry.finish_update != null) {
          entry.finish_update()
          entry.finish_update = undefined
        }
        if (rendered && (!(entry instanceof Placement) || entry.portals == null || entry.settled)) { entry.commit() }
        entry.notify()
      })
      React.useLayoutEffect(() => renderer.restore_moved(), [version])
      return version
    }

    function use_mount(entry: Children, target: ProxyTarget, active: boolean): void {
      React.useEffect(() => {
        if (!active) { return }
        const handlers = () => target._lifecycle_handlers.get("mounted")!
        if (handlers().length === 0) { return }
        const fire = () => handlers().forEach(cb => cb())
        if (entry.children_ready()) { fire(); return }
        const stop = entry.on_children_change(() => {
          stop()
          fire()
        })
        return stop
      }, [entry, active])
    }

    this.Root = (props: any) => {
      use_children(children)
      use_mount(children, view, true)
      React.useLayoutEffect(() => {
        const {model} = view
        const {stylesheets, css_bundle, bundle} = model.properties
        const signals = [stylesheets.change, css_bundle.change, bundle.change]
        const el = model.root_node != null ? view.content_el : view.el
        const install = () => sheets.install(view.style_root, el, model, null, model.css_bundle, model.bundle === "url")
        let release = install()
        const update = () => {
          const previous = release
          release = install()
          previous()
        }
        for (const signal of signals) { signal.connect(update) }
        return () => {
          for (const signal of signals) { signal.disconnect(update) }
          release()
        }
      }, [])
      React.useLayoutEffect(() => view.model_proxy.on("lifecycle:update_layout", () => {
        renderer.layout_callbacks.forEach(cb => cb())
      }), [])
      return create(React.Fragment, null,
        create("style", null, ":where([data-pn-host]) {margin:var(--pn-margin,0);align-self:var(--pn-align,auto)}"),
        create(view.render_fn, props))
    }

    function Island({model, parent, slot, options}: NodeProps): any {
      const ref = React.useRef(null)
      const sizing = React.useRef(options)
      const resize = React.useRef(null)
      React.useLayoutEffect(() => {
        sizing.current = options
        resize.current?.()
      }, [options])
      React.useLayoutEffect(() => renderer.when_connected(ref.current, parent.host, () => {
        let active = true
        let island: UIElementView | undefined
        const sentinel = document.createElement("style")
        const done = renderer.begin()
        const size = () => { if (island != null) { size_child(island, sizing.current) } }
        void build_view(model, {parent: view}).then(async child => {
          if (!active || view.is_destroyed) { child.remove(); return }
          island = child
          renderer.islands.set(child, parent.placement(options))
          resize.current = size
          renderer.layout_callbacks.add(size)
          view.observe_island(child, true)
          parent.elements.set(slot, child.el)
          ref.current.append(child.el)
          view._child_rendered.set(child, false)
          view.render_child(child)
          view._child_rendered.set(child, true)
          size()
          mark(sentinel, child)
          renderer.watch_moves(child, sentinel)
          parent.notify()
          await child.ready
        }).catch(error => console.error(error)).finally(done)
        return () => {
          active = false
          done()
          if (island == null) { return }
          resize.current = null
          renderer.layout_callbacks.delete(size)
          renderer.islands.delete(island)
          renderer.unwatch_moves(island)
          parent.elements.delete(slot)
          view.observe_island(island, false)
          if (!island.is_destroyed) { island.remove() }
        }
      }), [model])
      return create("div", {ref, className: "child-wrapper", style: {display: "contents"}})
    }

    function Script({entry, target, render, version}: {entry: Placement, target: ComponentTarget, render: any, version: number}): any {
      const {model, host} = target
      const [, refresh] = React.useReducer((n: number) => n + 1, 0)
      React.useLayoutEffect(() => renderer.when_connected(host.content_el, host, () => {
        let active = true
        const el = host.content_el
        const done = renderer.begin()
        target.clear()
        el.replaceChildren()
        entry.settled = false
        entry.committed.clear()
        void Promise.resolve().then(() => render({model: host.model, host, el, data: model.data})).then(out => {
          if (!active || entry.finish_update != null) { return }
          if (out instanceof Element) { el.replaceChildren(out) }
          renderer.place_waiting()
          renderer.restore_moved()
          entry.settled = true
          entry.commit()
          entry.notify()
          target.call("after_render")
          target.call("mounted")
          target.call("after_layout")
        }).catch(error => console.error(error)).finally(done)
        return () => {
          active = false
          done()
          entry.portals!.forEach(({el}) => el.remove())
        }
      }), [render, version])
      const slots = entry.list()
      React.useLayoutEffect(() => {
        entry.refresh = refresh
        return () => { entry.refresh = undefined }
      }, [entry])
      React.useLayoutEffect(() => {
        const live = new Set(slots.map(slot => slot.key))
        for (const [key, {el}] of entry.portals!) {
          if (live.has(key)) { continue }
          el.remove()
          entry.portals!.delete(key)
        }
      })
      const children = slots.map(slot => {
        const target = entry.portal(slot.key)
        return portal(entry.node(slot, target.options), target.el, slot.key)
      })
      return create(React.Fragment, null, ...children)
    }

    const ids = new Set<string>()
    let next_id = 0

    function use_box(entry: Placement, {parent, slot, options, model}: NodeProps, extra?: CSSStyles) {
      const bind = React.useCallback((el: HTMLElement | null) => {
        if (el == null) { return }
        entry.el = el
        parent.elements.set(slot, el)
        const id = model.html_id ?? model.id
        el.id = ids.has(id) ? `${id}-${++next_id}` : id
        ids.add(el.id)
      }, [entry])
      React.useLayoutEffect(() => () => {
        ids.delete(entry.el.id)
        parent.elements.delete(slot)
      }, [entry])
      const bundle = model instanceof ReactiveESM ? model.css_bundle : model instanceof HTML ? html_css : null
      const imported = model instanceof ReactiveESM && model.bundle === "url"
      const class_name = model instanceof ReactiveESM ? css_class_name(model.class_name) : `bk-${model.type.replaceAll(".", "-")}`
      const [sheet_version, restyle] = React.useReducer((n: number) => n + 1, 0)
      const installed = React.useRef(null)
      React.useLayoutEffect(() => {
        const previous = installed.current
        installed.current = sheets.install(view.style_root, entry.el, model, class_name, bundle, imported)
        previous?.()
      }, [model.stylesheets, bundle, imported, sheet_version])
      React.useLayoutEffect(() => {
        const sources = model.stylesheets.filter(sheet => sheet instanceof StyleSheet)
        for (const source of sources) { source.change.connect(restyle) }
        return () => {
          for (const source of sources) { source.change.disconnect(restyle) }
        }
      }, [model.stylesheets])
      React.useLayoutEffect(() => () => {
        installed.current?.()
        installed.current = null
      }, [entry])
      React.useLayoutEffect(() => {
        // A component may size its own box, and redoes so after a layout.
        if (style_box(entry.el, entry.styles, model, options, extra)) { entry.on_layout?.() }
      }, [
        entry, options, extra, model.align, model.width, model.height, model.width_policy, model.height_policy,
        model.sizing_mode, model.aspect_ratio, model.margin, model.min_width, model.min_height, model.max_width,
        model.max_height, model.styles, model.css_variables, model.visible,
      ])
      React.useLayoutEffect(() => {
        parent.notify()
        entry.notify()
      })
      const own = model instanceof ReactiveESM && !model.css_classes.includes(class_name) ? class_name : undefined
      return {ref: bind, className: [...model.css_classes, class_name].join(" "), "data-pn-host": "", "data-pn-class": own}
    }

    function Native(props: NodeProps): any {
      const {model, parent} = props
      const [entry]: [Placement] = React.useState(() => new Placement(renderer, model, parent.placement(props.options)))
      const [, refresh] = React.useReducer((n: number) => n + 1, 0)
      React.useLayoutEffect(() => {
        if (!is_flex(model)) { return }
        model.data.change.connect(refresh)
        return () => model.data.change.disconnect(refresh)
      }, [model])
      const direction = model instanceof Column ? "column" : "row"
      const flex = model instanceof Row || model instanceof Column ? {
        display: "flex", flex_direction: direction, gap: `${model.spacing}px`,
      } : undefined
      const attrs = use_box(entry, props, flex)
      if (model instanceof HTML) {
        return create("div", attrs, create(Markup, {model}))
      }
      const children = entry.list().map(slot => entry.node(slot, flex != null ? {direction} : {}))
      if (is_flex(model)) {
        const data = model.data as any
        const style = {
          display: "flex", flexWrap: data.flex_wrap, justifyContent: data.justify_content,
          flexDirection: data.flex_direction, alignContent: data.align_content, alignItems: data.align_items,
          gap: data.gap, height: "100%",
        }
        return create("div", attrs, create("div", {style, id: `flexbox-${model.id}`}, children))
      }
      return create("div", attrs, children)
    }

    function Markup({model}: {model: HTML}): any {
      const ref = React.useRef(null)
      React.useLayoutEffect(() => {
        const el = ref.current
        const blocks: Block[] = []
        let dirty = Infinity
        let frame: number | null = null
        const cancel = () => {
          if (frame != null) { cancelAnimationFrame(frame) }
          frame = null
          dirty = Infinity
        }
        const render = () => {
          cancel()
          blocks.length = 0
          el.innerHTML = html_decode(model.text) ?? model.text
          if (model.run_scripts) { run_scripts(el) }
          decorate([el], model, view.root)
        }
        const stream = (start: number) => {
          dirty = Math.min(dirty, start)
          frame ??= requestAnimationFrame(() => {
            const added = update_blocks(el, model, blocks, model.stream_text, dirty)
            frame = null
            dirty = Infinity
            decorate(added, model, view.root)
          })
        }
        render()
        model.properties.text.change.connect(render)
        model.streamed.connect(stream)
        return () => {
          cancel()
          model.properties.text.change.disconnect(render)
          model.streamed.disconnect(stream)
        }
      }, [model])
      return create("div", {ref, style: {width: "100%", height: "100%"}})
    }

    const targets = new WeakMap<Element, ComponentTarget>()
    const observer = new ResizeObserver(entries => {
      for (const {target: el} of entries) {
        const target = targets.get(el)
        target?.call("resize")
        target?.call("after_layout")
      }
    })

    function Component(props: NodeProps & {model: ReactiveESM}): any {
      const {model, parent} = props
      const [entry, target]: [Placement, ComponentTarget] = React.useMemo(() => {
        const entry = new Placement(renderer, model, parent.placement(props.options))
        const target = new ComponentTarget(model, entry)
        if (!(model instanceof ReactComponent)) { entry.portals = new Map() }
        Object.assign(entry.host, {model: entry.portals == null ? proxy(target) :
          new Proxy(target, {get: model_getter, set: model_setter})})
        return [entry, target]
      }, [model])
      const [mounted, mount] = React.useState(false)
      const version = use_children(entry, mounted)
      const attrs = use_box(entry, props)
      use_mount(entry, target, mounted && entry.portals == null)
      React.useLayoutEffect(() => {
        model._event_views.add(target)
        const layout = () => target.call("update_layout")
        renderer.layout_callbacks.add(layout)
        entry.on_layout = layout
        targets.set(entry.el, target)
        observer.observe(entry.el)
        entry.removed = false
        mount(true)
        return () => {
          entry.removed = true
          observer.unobserve(entry.el)
          targets.delete(entry.el)
          renderer.layout_callbacks.delete(layout)
          entry.on_layout = undefined
          model._event_views.delete(target)
          target.call("remove")
          target.clear()
        }
      }, [entry])
      const mod = model.resolved_module
      const render = mod.default?.render ?? mod.render
      const host = entry.host
      const content = entry.portals == null ? mounted && create(render, {model: host.model, host}) :
        create(React.Fragment, null, create("div", {
          ref: (el: HTMLElement | null) => { if (el != null) { entry.content = el } }, style: {width: "100%", height: "100%"},
        }), mounted && create(Script, {entry, target, render, version: model.render_policy === "manual" ? 0 : version}))
      return create("div", attrs, content)
    }

    this.Node = React.memo((props: NodeProps) => {
      const {model, parent, slot} = props
      const [, refresh] = React.useReducer((n: number) => n + 1, 0)
      React.useLayoutEffect(() => {
        parent.placed.add(slot)
        return () => parent.placed.delete(slot)
      }, [])
      React.useLayoutEffect(() => {
        model.change.connect(refresh)
        if (model instanceof HTML) { model.streamed.connect(refresh) }
        return () => {
          model.change.disconnect(refresh)
          if (model instanceof HTML) { model.streamed.disconnect(refresh) }
        }
      }, [model])
      const adapted = model instanceof ReactiveESM && model.data.esm_constants?.hostable === true &&
        (model instanceof ReactComponent ? model.root_node == null : model.default_view === ReactiveESMView && portal != null)
      const compiled = adapted ? model.compiled_module : null
      const [settled, settle] = React.useState(null)
      // A shim alone is already loaded by the module import. Keep ready portal children synchronous.
      const spec = adapted ? model.external_resources : null
      const resources = (spec?.libs?.length ?? 0) > 0 || (spec?.css?.length ?? 0) > 0
      const pending = adapted && compiled != null && model.compile_error == null && settled?.compiled !== compiled &&
        (resources || model.resolved_module === undefined ||
          (model.resolved_module != null && model.resolved_render_module == null))
      React.useLayoutEffect(() => {
        if (!pending) { return }
        const done = renderer.begin()
        let active = true
        const modules = compiled.then(mod => mod == null ? null : model.render_module)
        void Promise.all([modules, await_resources(model)]).then(([, error]) => {
          if (active) { settle({compiled, error}) }
        }, error => {
          console.error(error)
          if (active) { settle({compiled, failed: true}) }
        })
        return () => { active = false; done() }
      }, [pending, compiled])
      if (pending || (adapted && model.compile_error == null &&
          (model.resolved_module == null || (settled?.compiled === compiled && settled.failed)))) { return null }
      if (settled?.compiled === compiled && settled.error != null) { return create(Island, props) }
      if (needs_shadow_root(model)) { return create(Island, props) }
      if (native(model)) { return create(Native, props) }
      if (!adapted || !model.resolved_module) { return create(Island, props) }
      if (model instanceof ReactComponent) {
        const child = model.resolved_render_module?.default
        if (child?.React.useState !== React.useState || ((model.usesMui || child.emotion) && !libs.createCache)) {
          return create(Island, props)
        }
      }
      return create(Component, props)
    }, (a: NodeProps, b: NodeProps) => a.model === b.model && a.parent === b.parent &&
      a.slot === b.slot && is_equal(a.options, b.options))
  }
}
