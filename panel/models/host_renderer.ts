import {build_view} from "@bokehjs/core/build_views"
import type {LayoutDOM} from "@bokehjs/models/layouts/layout_dom"
import type {UIElementView} from "@bokehjs/models/ui/ui_element"

import {handle, layout, size_child} from "./component_host"
import type {ChildOptions, ChildPlacement, ComponentHost} from "./component_host"
import type {ReactComponentView, ReactLibs} from "./react_component"
import {ReactiveESM, ReactiveESMView, css_class_name, model_getter, model_setter} from "./reactive_esm"
import type {ProxyTarget} from "./reactive_esm"

type Host = ComponentHost<unknown>
type Slot = {key: string, model: LayoutDOM}
type NodeProps = {model: LayoutDOM, parent: Children, slot: string, options: ChildOptions}
type ReactClass = typeof import("./react_component").ReactComponent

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

class Children {
  host: Host
  elements = new Map<string, HTMLElement>()
  listeners = new Set<() => void>()
  snapshot: HTMLElement[] = []
  portals?: Map<string, {el: HTMLElement, options: ChildOptions}>

  constructor(readonly renderer: HostRenderer, readonly model: LayoutDOM) {}

  list(name?: string): Slot[] {
    const {model} = this
    if (!(model instanceof ReactiveESM)) { return [] }
    const names: string[] = name == null ? model.children : model.children.includes(name) ? [name] : []
    return names.flatMap(key => slots(key, model.data[key]))
  }

  has_child(host: Host): boolean { return host.parent === this.host }

  child_elements(name?: string): HTMLElement[] {
    return this.list(name).flatMap(({key}) => this.elements.get(key) ?? [])
  }

  children_ready(): boolean {
    return this.list().every(({key}) => this.elements.has(key))
  }

  on_children_change(callback: () => void): () => void {
    if (!this.listeners.size) { this.snapshot = this.child_elements() }
    this.listeners.add(callback)
    return () => this.listeners.delete(callback)
  }

  notify(): void {
    if (!this.listeners.size || !this.children_ready()) { return }
    const elements = this.child_elements()
    if (elements.length === this.snapshot.length && elements.every((el, i) => el === this.snapshot[i])) { return }
    this.snapshot = elements
    this.listeners.forEach(cb => cb())
  }

  node({key, model}: Slot, options: ChildOptions): any {
    const {libs, Node} = this.renderer
    return libs.React.createElement(Node, {key, id: model.id, slot: key, parent: this, model, options})
  }

  render_children(name: string, options: ChildOptions = {}): any {
    const {model} = this
    if (!(model instanceof ReactiveESM) || !model.children.includes(name)) { return undefined }
    const nodes = this.list(name).map(slot => {
      if (this.portals == null) { return this.node(slot, options) }
      let portal = this.portals.get(slot.key)
      if (portal == null) {
        const el = document.createElement("div")
        el.style.display = "contents"
        portal = {el, options}
        this.portals.set(slot.key, portal)
      }
      portal.options = options
      return portal.el
    })
    return Array.isArray(model.data[name]) ? nodes : nodes[0]
  }
}

class Placement extends Children {
  el: HTMLElement
  content?: HTMLElement

  constructor(renderer: HostRenderer, model: LayoutDOM, parent: Host) {
    super(renderer, model)
    const entry = this
    const root = renderer.view.host
    this.host = {
      parent, root: root.root, is_root: false, is_document_root: false, shares_style_root: true,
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
        return parent.page_el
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
  }
}

class ComponentTarget implements ProxyTarget {
  accessed_properties: string[] = []
  accessed_children: string[] = []
  _proxy_methods = new Map()
  _lifecycle_handlers = new Map<string, (() => void)[]>([
    ["update_layout", []], ["after_layout", []], ["after_render", []], ["resize", []], ["remove", []], ["mounted", []],
  ])
  events = new Set<(data: unknown) => void>()

  constructor(readonly model: ReactiveESM, readonly host: Host) {}

  on_event(cb: (data: unknown) => void): void { this.events.add(cb) }
  remove_on_event(cb: (data: unknown) => void): boolean { return this.events.delete(cb) }
  _dispatch_event(data: unknown): void { this.events.forEach(cb => cb(data)) }
  call(name: string): void { this._lifecycle_handlers.get(name)!.forEach(cb => cb()) }

  clear(): void {
    this.events.clear()
    this._lifecycle_handlers.forEach(handlers => handlers.splice(0))
    this.model.disconnect_watchers(this)
  }
}

function when_connected(el: HTMLElement, host: Host, run: () => () => void): () => void {
  if (el.isConnected) { return run() }
  let stop: (() => void) | undefined
  const observer = new MutationObserver(() => {
    if (!el.isConnected) { return }
    observer.disconnect()
    stop = run()
  })
  observer.observe(host.style_root instanceof ShadowRoot ? host.style_root : document, {subtree: true, childList: true})
  return () => { observer.disconnect(); stop?.() }
}

export class HostRenderer {
  readonly children: Children
  readonly islands = new Map<UIElementView, ChildPlacement>()
  readonly Root: (props: any) => any
  readonly Node: any
  readonly layout_callbacks = new Set<() => void>()
  pending = 0
  private resolve?: () => void

  // Keep the original ready promise pending while one commit starts more work.
  begin(): () => void {
    if (!this.pending++) {
      this.view.track_mount(new Promise<void>(resolve => { this.resolve = resolve }))
    }
    let done = false
    return () => {
      if (done) { return }
      done = true
      if (!--this.pending) {
        this.resolve!()
        if (!this.view.is_destroyed) { this.view.notify_finished() }
      }
    }
  }

  constructor(readonly view: ReactComponentView, readonly libs: ReactLibs, ReactComponent: ReactClass, proxy: (target: ProxyTarget) => any) {
    const {React} = libs
    const create = React.createElement
    const renderer = this
    const children = this.children = new Children(this, view.model)
    children.host = view.host
    const portal = libs.createPortal ?? libs.react_dom?.createPortal

    function use_children(entry: Children): void {
      const {model} = entry
      const [, refresh] = React.useReducer((n: number) => n + 1, 0)
      React.useLayoutEffect(() => {
        if (!(model instanceof ReactiveESM)) { return }
        const signals = model.children.map((name: string) => model.data.property(name).change)
        for (const signal of signals) { signal.connect(refresh) }
        return () => { for (const signal of signals) { signal.disconnect(refresh) } }
      }, [model])
      React.useLayoutEffect(() => entry.notify())
    }

    this.Root = (props: any) => {
      use_children(children)
      React.useLayoutEffect(() => view.model_proxy.on("lifecycle:update_layout", () => {
        renderer.layout_callbacks.forEach(cb => cb())
      }), [])
      return create(view.render_fn, props)
    }

    function Island({model, parent, slot, options}: NodeProps): any {
      const ref = React.useRef(null)
      const sizing = React.useRef(options)
      sizing.current = options
      React.useLayoutEffect(() => when_connected(ref.current, parent.host, () => {
        let active = true
        let island: UIElementView | undefined
        const done = renderer.begin()
        const size = () => { if (island != null) { size_child(island, sizing.current) } }
        build_view(model, {parent: view}).then(async child => {
          if (!active || view.is_destroyed) { child.remove(); return }
          island = child
          renderer.islands.set(child, {parent: parent.host, root: false})
          renderer.layout_callbacks.add(size)
          view.observe_island(child, true)
          parent.elements.set(slot, child.el)
          ref.current.append(child.el)
          view._child_rendered.set(child, false)
          view.render_child(child)
          view._child_rendered.set(child, true)
          size()
          parent.notify()
          await child.ready
        }).finally(done)
        return () => {
          active = false
          done()
          if (island == null) { return }
          renderer.layout_callbacks.delete(size)
          renderer.islands.delete(island)
          parent.elements.delete(slot)
          view.observe_island(island, false)
          if (!island.is_destroyed) { island.remove() }
        }
      }), [model])
      return create("div", {ref, className: "child-wrapper"})
    }

    function Script({entry, target, render}: {entry: Placement, target: ComponentTarget, render: any}): any {
      const {model, host} = target
      const [, refresh] = React.useReducer((n: number) => n + 1, 0)
      React.useLayoutEffect(() => when_connected(host.content_el, host, () => {
        let generation = 0
        const el = host.content_el
        const run = () => {
          const current = ++generation
          target.clear()
          el.replaceChildren()
          Promise.resolve(render({model: host.model, host, el, data: model.data})).then(out => {
            if (generation !== current) { return }
            if (out instanceof Element) { el.replaceChildren(out) }
            refresh()
            target.call("after_render")
            target.call("mounted")
            target.call("after_layout")
          })
        }
        run()
        const signals = model.render_policy === "manual" ? [] : model.children.map((name: string) => model.data.property(name).change)
        for (const signal of signals) { signal.connect(run) }
        return () => {
          generation++
          for (const signal of signals) { signal.disconnect(run) }
        }
      }), [render])
      const children = entry.list().map(slot => {
        let target = entry.portals!.get(slot.key)
        if (target == null) {
          const el = document.createElement("div")
          el.style.display = "contents"
          target = {el, options: {}}
          entry.portals!.set(slot.key, target)
        }
        return portal(entry.node(slot, target.options), target.el, slot.key)
      })
      return create(React.Fragment, null, ...children)
    }

    const ids = new Set<string>()
    let next_id = 0

    function Component({model, parent, slot, options}: NodeProps & {model: ReactiveESM}): any {
      const [entry, target]: [Placement, ComponentTarget] = React.useMemo(() => {
        const entry = new Placement(renderer, model, parent.host)
        const target = new ComponentTarget(model, entry.host)
        if (!(model instanceof ReactComponent)) { entry.portals = new Map() }
        Object.assign(entry.host, {model: entry.portals == null ? proxy(target) :
          new Proxy(target, {get: model_getter, set: model_setter})})
        return [entry, target]
      }, [model])
      use_children(entry)
      const [mounted, mount] = React.useState(false)
      React.useLayoutEffect(() => {
        model._event_views.add(target)
        const layout = () => target.call("update_layout")
        renderer.layout_callbacks.add(layout)
        const observer = new ResizeObserver(() => { target.call("resize"); target.call("after_layout") })
        observer.observe(entry.el)
        mount(true)
        return () => {
          observer.disconnect()
          renderer.layout_callbacks.delete(layout)
          model._event_views.delete(target)
          target.call("remove")
          target.clear()
          ids.delete(entry.el.id)
          parent.elements.delete(slot)
        }
      }, [entry])
      const bind = React.useCallback((el: HTMLElement) => {
        if (el != null) {
          entry.el = el
          const id = model.html_id ?? model.id
          el.id = ids.has(id) ? `${id}-${++next_id}` : id
          ids.add(el.id)
          parent.elements.set(slot, el)
        }
      }, [entry])
      const mod = model.resolved_module
      const render = mod.default?.render ?? mod.render
      const host = entry.host
      const content = entry.portals == null ? mounted && create(render, {model: host.model, host}) :
        create(React.Fragment, null, create("div", {
          ref: (el: HTMLElement) => { if (el != null) { entry.content = el } }, style: {width: "100%", height: "100%"},
        }), mounted && create(Script, {entry, target, render}))
      const style = {width: model.width, height: model.height, ...options.style, ...model.styles}
      if (!model.visible) { style.display = "none" }
      return create("div", {ref: bind, style, "data-pn-host": "",
        className: [css_class_name(model.class_name), ...model.css_classes].join(" ")}, content)
    }

    this.Node = React.memo((props: NodeProps) => {
      const {model} = props
      const [, refresh] = React.useReducer((n: number) => n + 1, 0)
      React.useLayoutEffect(() => {
        model.change.connect(refresh)
        return () => model.change.disconnect(refresh)
      }, [model])
      const adapted = model instanceof ReactiveESM && model.data.esm_constants?.hostable === true &&
        (model instanceof ReactComponent ? model.root_node == null : model.default_view === ReactiveESMView && portal != null)
      const pending = adapted && !model.compile_error && (model.resolved_module === undefined || !model.resolved_render_module)
      React.useLayoutEffect(() => {
        if (!pending) { return }
        const done = renderer.begin()
        let active = true
        model.compiled_module?.then(() => model.render_module).then(() => { if (active) { refresh() } }, done)
        return () => { active = false; done() }
      }, [pending, adapted && model.compiled_module])
      if (pending) { return null }
      if (!adapted || !model.resolved_module || (model instanceof ReactComponent &&
          model.resolved_render_module?.default.React.useState !== React.useState)) {
        return create(Island, props)
      }
      return create(Component, props)
    })
  }
}
