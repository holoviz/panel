import type {BuildResult, Options, ViewStorage} from "@bokehjs/core/build_views"
import {build_views} from "@bokehjs/core/build_views"
import type {HasProps} from "@bokehjs/core/has_props"
import type {ViewOf} from "@bokehjs/core/view"
import {View} from "@bokehjs/core/view"
import type {StyleSheetLike} from "@bokehjs/core/dom"
import type {DOMView} from "@bokehjs/core/dom_view"
import {ClassList, InlineStyleSheet, ImportedStyleSheet} from "@bokehjs/core/dom"
import type {CSSStyles, CSSStyleSheetDecl} from "@bokehjs/core/css"
import type * as p from "@bokehjs/core/properties"
import {difference} from "@bokehjs/core/util/array"
import {assert} from "@bokehjs/core/util/assert"
import {isArray, isString} from "@bokehjs/core/util/types"
import type {LayoutDOM} from "@bokehjs/models/layouts/layout_dom"
import type {UIElement, UIElementView} from "@bokehjs/models/ui/ui_element"
import type {Transform} from "sucrase"

import {release_subscriptions, resolve_property} from "./component_host"
import {HostRenderer} from "./host_renderer"
import type {ProxyTarget} from "./reactive_esm"
import {discard_if_removed} from "./layout"
import {
  ReactiveESM, ReactiveESMView, css_class_name, model_getter, model_setter,
} from "./reactive_esm"

export class HostedStyleSheet extends InlineStyleSheet {
  host_id: string

  constructor(css?: string | CSSStyleSheetDecl, id?: string, override readonly persistent: boolean = false, host_id: string = "") {
    super(css, id, persistent)
    this.host_id = host_id
  }

  override replace(css: string, styles?: CSSStyles): void {
    css = css.replace(/:host\b/g, `#${this.host_id}`)
    super.replace(css, styles)
  }

  override prepend(css: string, styles?: CSSStyles): void {
    css = css.replace(/:host\b/g, `#${this.host_id}`)
    super.prepend(css, styles)
  }

  override append(css: string, styles?: CSSStyles): void {
    css = css.replace(/:host\b/g, `#${this.host_id}`)
    super.append(css, styles)
  }

}

async function _build_view<T extends HasProps>(view_cls: T["default_view"], model: T, options: Options<ViewOf<T>>): Promise<ViewOf<T>> {
  assert(view_cls != null, "model doesn't implement a view")
  const view = new view_cls({...options, model})
  view.initialize()
  await view.lazy_initialize()
  return view
}

// Custom build_views implementation which does not eagerly destroy old views
async function build_views_no_remove<T extends HasProps>(
  view_storage: ViewStorage<T>,
  models: T[],
  options: Options<ViewOf<T>> = {parent: null},
  cls: (model: T) => T["default_view"] = (model) => model.default_view,
): Promise<BuildResult<T>> {

  const to_remove = difference([...view_storage.keys()], models)

  const removed_views: ViewOf<T>[] = []
  for (const model of to_remove) {
    const view = view_storage.get(model)
    if (view != null) {
      view_storage.delete(model)
      removed_views.push(view)
    }
  }

  const created_views: ViewOf<T>[] = []
  const new_models = models.filter((model) => !view_storage.has(model))

  for (const model of new_models) {
    const view = await _build_view(cls(model), model, options)
    view_storage.set(model, view)
    // Connected before the next child is built, which may take a while,
    // e.g. to import its module: a change the server sends in the meantime
    // would otherwise reach a view that does not listen yet and be lost.
    view.connect_signals()
    created_views.push(view)
  }

  return {
    created: created_views,
    removed: removed_views,
  }
}

export class ReactComponentView extends ReactiveESMView {
  declare model: ReactComponent
  declare mui_cache?: unknown
  declare render_target?: HTMLElement
  declare style_cache: HTMLHeadElement
  model_getter = model_getter
  model_setter = model_setter
  renderer?: HostRenderer
  react_root: any = null
  mounted: boolean = false

  _force_update_callbacks: (() => void)[] = []
  _mounted_resolve: (() => void) | null = null
  _scheduled_removals: DOMView[] = []
  _dom_sentinel: HTMLStyleElement | null = null

  override initialize(): void {
    super.initialize()
    if (!this.use_shadow_dom) {
      (this as any).display = new HostedStyleSheet("", "display", false, this.model.id);
      (this as any).style = new HostedStyleSheet("", "style", false, this.model.id);
      (this as any).parent_style = new HostedStyleSheet("", "parent", true, this.model.id)
    }
  }

  get use_shadow_dom(): boolean {
    return this.model.use_shadow_dom || !(this.parent instanceof ReactComponentView) || this.parent.hosts_children
  }

  override get hosts_children(): boolean {
    return this.model.hosted && this.use_shadow_dom
  }

  override get child_models(): LayoutDOM[] {
    return this.hosts_children ? this.child_views.map(view => view.model as LayoutDOM) : super.child_models
  }

  override get child_views(): UIElementView[] {
    return this.hosts_children ? [...this.renderer?.islands.keys() ?? []] : super.child_views
  }

  override get_child_view(model: UIElement): UIElementView | undefined {
    return this.hosts_children ? this.child_views.find(child => child.model === model) : super.get_child_view(model)
  }

  track_mount(pending: Promise<void>): void {
    this._await_ready(pending)
  }

  observe_island(view: UIElementView, observe: boolean): void {
    if (observe) {
      this._resize_observer.observe(view.el, {box: "border-box"})
    } else {
      this._resize_observer.unobserve(view.el)
      this._child_rendered.delete(view)
    }
  }

  override render_esm(): void {
    // A removed view is never mounted and has already settled its promise in
    // `remove()`, so a new one, e.g. from a parent re-rendering a stale child
    // view, would block the root's `ready` for good.
    if (this.is_destroyed || this.model.compiled === null || this.model.render_module === null || this.container == null) {
      return
    }
    this._rendered = false
    this.accessed_properties = []
    for (const lf of this._lifecycle_handlers.keys()) {
      (this._lifecycle_handlers.get(lf) || []).splice(0)
    }
    release_subscriptions(this)
    this.model.disconnect_watchers(this)
    const mounted_promise = new Promise<void>((resolve) => {
      this._mounted_resolve = resolve
    })
    this.model.render_module.then((mod: any) => {
      if (this.container == null) {
        // Nothing will mount, so the ready promise has to be settled here or
        // the view never finishes and the document never goes idle.
        this._resolve_mounted()
        return
      }
      this.react_root = Promise.resolve(mod.default.render(this))
    }).catch((e: unknown) => {
      this._resolve_mounted()
      throw e
    })
    this._await_ready(mounted_promise)
  }

  setup_style_cache(): void {
    if (this.model.root_node) {
      this.style_cache = document.head
    } else {
      this.style_cache = document.createElement("head")
      this.shadow_el.insertBefore(this.style_cache, this.container)
    }
  }

  override render_error(error: SyntaxError): void {
    // A component that errored will never mount and so never settles its
    // promise via `after_rendered`.
    this._resolve_mounted()
    super.render_error(error)
  }

  /**
   * Settles the promise handed to `_await_ready` by `render_esm`. Safe to call
   * more than once; only the first call has an effect.
   */
  _resolve_mounted(): void {
    const resolve = this._mounted_resolve
    if (resolve == null) {
      return
    }
    this._mounted_resolve = null
    resolve()
  }

  on_force_update(cb: () => void): void {
    this._force_update_callbacks.push(cb)
  }

  force_update(): void {
    for (const cb of this._force_update_callbacks) {
      cb()
    }
  }

  override remove(): void {
    this._force_update_callbacks = []
    this.mounted = false
    // A view removed before it mounted still owes a resolution to the promise
    // handed to `_await_ready`, otherwise the root never reaches idle.
    this._resolve_mounted()
    if (this.use_shadow_dom) {
      super.remove()
      this.react_root?.then((root: any) => root?.unmount?.())
      this.flush_scheduled_removals()
    } else if (!this.is_destroyed) {
      // The el of a view nested in its parent's React tree is a container
      // owned by that tree, so DOMView.remove must not detach it; React does
      // on unmount. View.remove still disconnects signals, watchers and the
      // event dispatch, and removes the child views.
      this._resize_observer.disconnect()
      View.prototype.remove.call(this)
      this._applied_stylesheets.forEach((stylesheet) => stylesheet.uninstall())
      for (const cb of (this._lifecycle_handlers.get("remove") || [])) {
        cb()
      }
      this._child_callbacks.clear()
      this._child_rendered.clear()
      this._mounted.clear()
      this.child_changes?.clear()
      release_subscriptions(this)
    }
    this.react_root = null
  }

  get root_view(): ReactComponentView {
    let root: ReactComponentView = this
    while (!root.use_shadow_dom && root.parent instanceof ReactComponentView) {
      root = root.parent
    }
    return root
  }

  override user_stylesheets(): StyleSheetLike[] {
    return this.hosts_children ? [] : super.user_stylesheets()
  }

  protected override _apply_stylesheets(stylesheets: StyleSheetLike[]): void {
    const resolved_stylesheets = stylesheets.map((style) => isString(style) ? new InlineStyleSheet(style) : style)
    const root_view = this.root_view
    const target = root_view.shadow_el
    // When shadow DOM is disabled every component in the tree installs its
    // stylesheets into the same root, so the existing CSS is indexed once and
    // looked up by value. Scanning the root per stylesheet made this quadratic
    // in the number of components times the number of stylesheets each.
    const installed_css = new Set<string | null>()
    const installed_hrefs = new Set<string>()
    if (!this.use_shadow_dom) {
      for (const style of target.querySelectorAll("style")) {
        installed_css.add(style.textContent)
      }
      for (const link of target.querySelectorAll("link")) {
        installed_hrefs.add(link.href)
      }
    }
    resolved_stylesheets.forEach((stylesheet) => {
      if (!this.use_shadow_dom) {
        if (stylesheet instanceof InlineStyleSheet) {
          if (installed_css.has(stylesheet.css)) {
            return
          }
          installed_css.add(stylesheet.css)
        } else if (stylesheet instanceof ImportedStyleSheet) {
          const {href} = (stylesheet as any).el
          if (installed_hrefs.has(href)) {
            return
          }
          installed_hrefs.add(href)
        }
      }
      this._applied_stylesheets.push(stylesheet)
      stylesheet.install(target)
    })
  }

  override render(): void {
    if (this.react_root) {
      this.react_root.then((root: any) => root?.unmount?.())
    }
    this._force_update_callbacks = []
    this.mounted = false
    // `super.render()` calls `render_esm`, which installs a fresh promise, so
    // settle any promise the previous render left outstanding first.
    this._resolve_mounted()
    super.render()
  }

  override r_after_render(): void {
    // If the DOM node was re-inserted, e.g. due to the parent
    // children changing order we must force an update in the
    // React component to ensure anything depending on the DOM
    // structure (e.g. emotion caches) is updated
    if (!this.model.use_shadow_dom) { this._apply_visible() }
    super.r_after_render()
    if (this.use_shadow_dom && this._dom_reinserted()) {
      this.force_update()
      this._mark_dom()
    }
  }

  /**
   * Re-inserting a node recreates the style sheets in its shadow root from
   * their text, dropping rules added through the CSSOM, which is how emotion
   * injects styles. A sentinel holding one CSSOM rule detects exactly that,
   * so that the parent re-rendering, which walks every child, only forces an
   * update (and a rebuild of the emotion cache) on the children it moved.
   */
  protected _dom_reinserted(): boolean {
    const sheet = this._dom_sentinel?.sheet
    return sheet == null || sheet.cssRules.length === 0
  }

  protected _mark_dom(): void {
    let sentinel = this._dom_sentinel
    if (sentinel == null || sentinel.parentNode !== this.shadow_el) {
      sentinel = document.createElement("style")
      this.shadow_el.append(sentinel)
      this._dom_sentinel = sentinel
    }
    sentinel.sheet?.insertRule(":host {}")
  }

  override get content_el() { return this.render_target ?? this.container }
  override get style_root() {
    const root = this.root_view
    return root.model.root_node ? document.head : root.shadow_el
  }
  override get emotion_cache() { return this.root_view.mui_cache ?? null }

  override async build_child_views(): Promise<UIElementView[]> { // TODO BuildResult<UIElement>
    if (this.hosts_children) { return [] }
    const build_fn = this.model.use_shadow_dom ? build_views_no_remove : build_views
    const {created, removed} = await build_fn(this._child_views, this.child_models, {parent: this})

    for (const view of removed) {
      this._resize_observer.unobserve(view.el)
      if (this.model.use_shadow_dom) {
        this._child_rendered.delete(view)
        if (created.length) {
          this._scheduled_removals.push(view)
        } else {
          view.remove()
        }
      }
    }

    for (const view of created) {
      this._resize_observer.observe(view.el, {box: "border-box"})
    }

    return created
  }

  protected override async _update_children_pass(): Promise<void> {
    const created_children = new Set(await this.build_child_views())
    if (discard_if_removed(this, created_children)) {
      // The views this build replaced were queued after remove() flushed.
      this.flush_scheduled_removals()
      return
    }

    const new_views = this._group_new_views(created_children)
    if (created_children.size > 0) {
      this.host.update_layout()
    }

    for (const child of this.model.children) {
      const callbacks = this._child_callbacks.get(child) || []
      const new_children = new_views.get(child) || []
      if (new_children) {
        for (const callback of callbacks) {
          callback(new_children)
        }
      }
    }
    this._update_children()
    // Removals are normally drained by the replacement child once it mounts,
    // but a child that never mounts would leak the old views, so flush any
    // that are still pending after React has had a chance to commit.
    setTimeout(() => this.flush_scheduled_removals(), 0)
  }

  flush_scheduled_removals(): void {
    const removals = this._scheduled_removals
    this._scheduled_removals = []
    for (const view of removals) {
      if (!view.is_destroyed) {
        view.remove()
      }
    }
  }

  override _on_mounted(): void {
    this.invalidate_layout()
    this.mounted = true
  }

  override has_finished(): boolean {
    return super.has_finished() && this._rendered && !this.renderer?.pending
  }

  patch_container(container: HTMLDivElement): void {
    this.el = this.container = container
    this._update_stylesheets()
    this.class_list = new ClassList(this.container.classList)
    this._apply_html_attributes()
  }

  override after_rendered(): void {
    const handlers = (this._lifecycle_handlers.get("after_render") || [])
    for (const cb of handlers) {
      cb()
    }
    if (!this._rendered) {
      for (const cb of (this._lifecycle_handlers.get("after_layout") || [])) {
        cb()
      }
    }
    this._rendered = true
    if (this._mounted_resolve) {
      const child_ready: Promise<void>[] = []
      for (const child_view of this.child_views) {
        child_ready.push(child_view.ready)
      }
      if (child_ready.length > 0) {
        Promise.all(child_ready).then(() => this._resolve_mounted())
      } else {
        this._resolve_mounted()
      }
    }
    this.finish()
  }
}

export type ReactLibs = {
  React: any
  createRoot: any
  createPortal?: any
  flushSync?: any
  react_dom?: any
  createCache?: any
  CacheProvider?: any
}

const REACT_PACKAGES = ["react", "react-dom", "react-dom/client", "@emotion/cache", "@emotion/react"]

function react_libs_code(mui: boolean): string {
  if (mui) {
    return `
import * as React from "react"
import { flushSync, createPortal } from "react-dom"
import { createRoot } from "react-dom/client"
import createCache from "@emotion/cache"
import { CacheProvider } from "@emotion/react"
export default {React, createRoot, flushSync, createPortal, createCache, CacheProvider}`
  }
  return `
import * as React from "react"
import { flushSync, createPortal } from "react-dom"
import { createRoot } from "react-dom/client"
export default {React, createRoot, flushSync, createPortal}`
}

type ReactWrappers = {
  Child: any
  Component: any
  ErrorBoundary: any
  emotion_components: WeakMap<object, any>
}

// Keyed by React so each React instance (one per bundle) gets its own
// classes, defined once rather than per render: a component type that is new
// on every render makes React remount the subtree and drop its state.
const REACT_WRAPPERS = new WeakMap<object, ReactWrappers>()

// A Component element is keyed by its view, so a view that replaces another
// in the same slot remounts instead of inheriting the old view's hook state.
const VIEW_KEYS = new WeakMap<ReactComponentView, number>()

let view_key_counter = 0

function view_key(view: ReactComponentView): number {
  let key = VIEW_KEYS.get(view)
  if (key === undefined) {
    key = view_key_counter++
    VIEW_KEYS.set(view, key)
  }
  return key
}

// One emotion key for every component: class names only have to be unique
// within a shadow root, and a shared key makes the compiled CSS of a style
// identical across components, so it can be compiled once and replayed.
const EMOTION_KEY = "pnl"

// Compiled rules by selector and style hash, per emotion instance.
const EMOTION_RULES = new WeakMap<object, Map<string, string[]>>()

/**
 * Wraps an emotion cache so that each style is compiled by stylis once per
 * page and its rules replayed into the other components' sheets. Each
 * component still gets its own rules in its own shadow root, so the cascade
 * is unchanged.
 */
function share_emotion_rules(cache: any, createCache: object): any {
  let compiled = EMOTION_RULES.get(createCache)
  if (compiled == null) {
    compiled = new Map()
    EMOTION_RULES.set(createCache, compiled)
  }
  const rules_cache = compiled
  const insert = cache.insert
  cache.insert = (selector: string, serialized: any, sheet: any, should_cache: boolean) => {
    const key = `${selector}\u0000${serialized.name}`
    const rules = rules_cache.get(key)
    if (rules == null) {
      const recorded: string[] = []
      insert(selector, serialized, {insert: (rule: string) => { recorded.push(rule); sheet.insert(rule) }}, should_cache)
      rules_cache.set(key, recorded)
      return
    }
    for (const rule of rules) {
      sheet.insert(rule)
    }
    if (should_cache) {
      cache.inserted[serialized.name] = true
    }
  }
  return cache
}

function react_wrappers(libs: ReactLibs): ReactWrappers {
  const cached = REACT_WRAPPERS.get(libs.React)
  if (cached != null) {
    return cached
  }
  const {React} = libs

  class Child extends React.PureComponent {
    declare props: any
    declare state: any
    declare setState: any
    render_callback: ((new_views: UIElementView[]) => void) | null = null
    containerRef: any = React.createRef()

    constructor(props: any) {
      super(props)
      this.state = {rendered: null}
      // Registers the child as tracked but not yet rendered. React's render
      // phase has to stay free of side effects, since a render may be
      // discarded without ever committing, so the flag is only ever flipped
      // here and from getSnapshotBeforeUpdate.
      this._mark_stale()
    }

    _mark_stale() {
      const view = this.view
      if (view) {
        this.props.parent._child_rendered.set(view, false)
      }
    }

    updateElement() {
      const el = this.view?.el
      if (el && this.containerRef.current && !this.containerRef.current.contains(el)) {
        this.containerRef.current.innerHTML = ""
        this.containerRef.current.appendChild(el)
      }
    }

    get view(): any {
      const model = this.props.model ?? this.props.parent.model.data[this.props.name]
      return this.props.parent.get_child_view(model)
    }

    get element() {
      const view = this.view
      return view == null ? null : view.el
    }

    get use_shadow_dom() {
      return this.view?.model.use_shadow_dom || (this.view?.react_root === undefined)
    }

    _render_nested(view: any, flush: boolean) {
      view.patch_container(this.containerRef.current)
      const apply = (mod: any) => {
        if (view.is_destroyed) {
          return
        }
        if (flush) {
          this.props.parent.flush_scheduled_removals()
        }
        this.setState(
          {rendered: mod.default.render(view)},
          () => {
            if (view.is_destroyed) {
              return
            }
            this.props.parent.notify_mount(this.props.name, view.model.id)
            view.r_after_render()
            view.after_rendered()
          },
        )
      }
      // Rendering synchronously once the module is loaded lets a nested tree
      // mount in one commit instead of one commit per level.
      const mod = view.model.resolved_render_module
      if (mod != null) {
        apply(mod)
      } else {
        view.model.render_module.then(apply)
      }
    }

    componentDidMount() {
      const view = this.view
      this.render_callback = (new_views: UIElementView[]) => {
        const view = this.view
        if (!view || !new_views.includes(view)) {
          return
        }
        this.updateElement()
        if (this.use_shadow_dom) {
          this.props.parent.flush_scheduled_removals()
          this.props.parent.render_child(view)
          this.props.parent._child_rendered.set(view, true)
        } else {
          this._render_nested(view, true)
        }
      }
      this.props.parent.on_child_render(this.props.name, this.render_callback)
      if (view == null) {
        return
      }
      this.props.parent.flush_scheduled_removals()
      if (this.use_shadow_dom) {
        this.updateElement()
        this.props.parent.render_child(view)
        this.props.parent._child_rendered.set(view, true)
        this.props.parent.notify_mount(this.props.name, view.model.id)
      } else {
        this._render_nested(view, false)
      }
    }

    componentWillUnmount() {
      if (this.render_callback) {
        this.props.parent.remove_on_child_render(this.props.name, this.render_callback)
      }
      // The mount bookkeeping lives on the parent, and the view may already be
      // gone by the time React unmounts us, so fall back to the model id prop.
      const id = this.view?.model.id ?? this.props.id
      if (id != null) {
        this.props.parent.notify_mount(this.props.name, id, true)
      }
    }

    getSnapshotBeforeUpdate() {
      // Commit-phase equivalent of the constructor's registration: the view
      // this Child renders may have been swapped out, so the incoming one is
      // registered as stale here rather than during render.
      this._mark_stale()
      return null
    }

    componentDidUpdate() {
      if (this.use_shadow_dom) {
        this.updateElement()
      }
    }

    render() {
      const class_name = this.use_shadow_dom ? "child-wrapper" : css_class_name(this.view.model.class_name)
      return React.createElement("div", {id: this.view?.model.id, className: class_name, ref: this.containerRef}, this.state.rendered)
    }
  }

  class ErrorBoundary extends React.Component {
    declare props: any
    declare state: any

    constructor(props: any) {
      super(props)
      this.state = {hasError: false}
    }

    static getDerivedStateFromError() {
      return {hasError: true}
    }

    componentDidCatch(error: any) {
      this.props.view.render_error(error)
    }

    render() {
      if (this.state.hasError) {
        return React.createElement("div")
      }
      return React.createElement("div", {className: "error-wrapper"}, this.props.children)
    }
  }

  const wrappers = {
    Child,
    ErrorBoundary,
    Component: define_component(React, ErrorBoundary, null, null),
    emotion_components: new WeakMap(),
  }
  REACT_WRAPPERS.set(React, wrappers)
  return wrappers
}

/**
 * Returns the Component type for the libs. Non-bundled components with and
 * without MUI share one React instance from the same import map URL but load
 * different libs, so emotion is chosen by the libs rather than by React.
 */
function component_type(libs: ReactLibs): any {
  const wrappers = react_wrappers(libs)
  const {createCache, CacheProvider} = libs
  if (!uses_emotion(libs)) {
    return wrappers.Component
  }
  let Component = wrappers.emotion_components.get(createCache)
  if (Component == null) {
    Component = define_component(libs.React, wrappers.ErrorBoundary, createCache, CacheProvider)
    wrappers.emotion_components.set(createCache, Component)
  }
  return Component
}

function define_component(React: any, ErrorBoundary: any, createCache: any, CacheProvider: any): any {
  return class Component extends React.Component {
    declare props: any
    declare forceUpdate: any

    constructor(props: any) {
      super(props)
      this._init_cache()
    }

    _init_cache() {
      const {view} = this.props
      if (createCache != null && view.use_shadow_dom) {
        view.mui_cache = share_emotion_rules(createCache({
          key: EMOTION_KEY,
          prepend: true,
          container: view.style_cache,
        }), createCache)
      }
    }

    componentDidMount() {
      const {view} = this.props
      if (!view.use_shadow_dom) {
        return
      }
      view.on_force_update(() => {
        this._init_cache()
        this.forceUpdate()
      })
      view.after_rendered()
    }

    render() {
      const {view} = this.props
      let rendered = React.createElement(view.renderer?.Root ?? view.render_fn, this.props)
      if (view.model.dev) {
        rendered = React.createElement(ErrorBoundary, {view}, rendered)
      }
      if (CacheProvider != null && rendered && view.use_shadow_dom) {
        rendered = React.createElement(CacheProvider, {value: view.mui_cache}, rendered)
      }
      return rendered
    }
  }
}

// A repeated model shares one view, whose element can only be mounted once.
function unique_models(models: any[]): any[] {
  const seen = new Set<string>()
  return models.filter((model: any) => {
    if (seen.has(model.id)) {
      return false
    }
    seen.add(model.id)
    return true
  })
}

function model_value(model: any, attr: string): any {
  const prop = model.property(attr)
  return prop.is_unset ? undefined : prop.get_value()
}

/**
 * Binds a model property to React through `useSyncExternalStore`, so the
 * model is the only source of truth: the setter writes to the model and every
 * render reads the model's current value, including changes that landed
 * before the subscription was registered.
 */
function use_model_state(React: any, react_proxy: any, prop: string, model: any, attr: string): [any, (update: any) => void] {
  const subscribe = React.useCallback((notify: () => void) => {
    return react_proxy.on(`change:${prop}`, notify, true)
  }, [model, prop])
  const value = React.useSyncExternalStore(subscribe, () => model_value(model, attr))
  const setValue = React.useCallback((update: any) => {
    const current = model_value(model, attr)
    const next = typeof update === "function" ? update(current) : update
    if (!Object.is(next, current)) {
      model.setv({[attr]: next})
    }
  }, [model, attr])
  return [value, setValue]
}

/**
 * A param.Event is a trigger, not a value, so it is exposed as a local
 * counter that increments each time the event fires and is never written
 * back to the model.
 */
function use_event_state(React: any, react_proxy: any, prop: string, model: any, attr: string): [any, (update: any) => void] {
  const [count, setCount] = React.useState(() => model_value(model, attr))
  React.useEffect(() => {
    const cb = () => {
      if (model_value(model, attr)) {
        setCount((v: number) => v + 1)
        model.setv({[attr]: false})
      }
    }
    return react_proxy.on(`change:${prop}`, cb, true)
  }, [model, prop])
  return [count, setCount]
}

function react_model_proxy(view: ProxyTarget, libs: ReactLibs, Child?: any): any {
  const {React} = libs
  const react_proxy: any = new Proxy(view, {
    get(target: ProxyTarget, name: string) {
      if (name === "useMount") {
        return (callback: () => void) => React.useEffect(() => {
          return react_proxy.on("lifecycle:mounted", callback)
        }, [])
      } else if (name === "useState") {
        return (prop: string) => {
          const {target: model, name: attr} = resolve_property(target.model, prop)
          if (model?.properties?.[attr] == null) {
            throw ReferenceError(`Could not resolve ${prop} on ${target.model.class_name}`)
          }
          if (target.model.events.includes(attr)) {
            return use_event_state(React, react_proxy, prop, model, attr)
          }
          return use_model_state(React, react_proxy, prop, model, attr)
        }
      } else if (name === "get_child" && target instanceof ReactComponentView) {
        if (target.hosts_children) { return model_getter(target, "render_children") }
        return (child: string) => {
          const data_model = target.model.data
          const value = data_model.attributes[child]
          if (!isArray(value)) {
            return React.createElement(Child, {parent: target, name: child})
          }
          const [children_state, set_children] = React.useState(() => unique_models(value).map((model: any) =>
            React.createElement(Child, {parent: target, name: child, key: model.id, id: model.id, model}),
          ))
          React.useEffect(() => {
            // Compares against the latest state, not the closure's initial
            // one, and catches lists that only shrank.
            const update = () => {
              const current_models = unique_models(data_model.attributes[child])
              set_children((previous: any[]) => {
                if (previous.length === current_models.length &&
                    current_models.every((model: any, i: number) => model.id === previous[i].props.id)) {
                  return previous
                }
                return current_models.map((model: any) => (
                  React.createElement(Child, {parent: target, name: child, key: model.id, id: model.id, model})
                ))
              })
            }
            const cb = () => {
              // Commit replacements before the cleanup timer can remove the old views.
              const flush = libs.flushSync ?? libs.react_dom?.flushSync
              if (target._scheduled_removals.length > 0 && flush != null) {
                flush(update)
              } else {
                update()
              }
            }
            target.on_child_render(child, cb)
            return () => target.remove_on_child_render(child, cb)
          }, [])
          return children_state
        }
      }
      return model_getter(target, name)
    },
    set: model_setter,
  })
  return react_proxy
}

/**
 * Renders a view into a new React root, or, for a view nested in a parent
 * React tree without its own shadow root, returns the element for the parent
 * to render.
 */
/**
 * Whether components rendered with these libs need an emotion cache. Libs
 * only include emotion if the component uses MUI: a bundle only exports it
 * if it was compiled with MUI, and is sent without an import map to tell,
 * while the libs of other components are chosen by `usesMui`.
 */
function uses_emotion(libs: ReactLibs): boolean {
  return libs.createCache != null && libs.CacheProvider != null
}

// React renders each root in a scheduler task of its own and yields to the
// browser every 5ms, so when many roots mount at once, e.g. one per widget in
// a large layout, only a few mount per frame and the browser restyles and
// repaints the whole page for every one of those frames. Mounts are instead
// queued and flushed synchronously in batches, yielding once a batch has run
// for MOUNT_BUDGET ms.
//
// Nested roots are queued from their parent's mount, so each nesting level
// starts another microtask flush within the same task. The budget is therefore
// shared by every flush in a task, otherwise the levels of a deep layout would
// run back to back without ever yielding to the browser.
const MOUNT_BUDGET = 50
let pending_mounts: (() => void)[] = []
let mount_channel: MessageChannel | null = null
let task_start: number | null = null
let task_frame: CSSNumberish | null = null

function flush_mounts(): void {
  // A frame callback can run between the task that spent the budget and the
  // timer that clears it, so a new frame also starts a new budget.
  const frame = document.timeline.currentTime
  if (task_start == null || frame !== task_frame) {
    task_start = performance.now()
    task_frame = frame
    setTimeout(() => { task_start = null }, 0)
  }
  const start = task_start
  let i = 0
  while (i < pending_mounts.length && performance.now() - start < MOUNT_BUDGET) {
    try {
      pending_mounts[i++]()
    } catch (e) {
      // Errors raised while rendering used to surface from React's own task,
      // so they are re-raised without holding up the remaining mounts.
      queueMicrotask(() => { throw e })
    }
  }
  pending_mounts = pending_mounts.slice(i)
  if (pending_mounts.length > 0) {
    mount_channel!.port2.postMessage(null)
  }
}

function queue_mount(mount: () => void): void {
  if (mount_channel == null) {
    mount_channel = new MessageChannel()
    mount_channel.port1.onmessage = () => {
      task_start = null
      flush_mounts()
    }
  }
  pending_mounts.push(mount)
  if (pending_mounts.length === 1) {
    // The first batch runs in a microtask rather than in a task of its own,
    // so a root mounted in response to a commit, e.g. a child replacing
    // another, renders before the browser paints its still empty container.
    queueMicrotask(flush_mounts)
  }
}

function mount_root(view: ReactComponentView, root: any, rendered: any, flushSync: any): void {
  const mount = () => {
    try {
      root.render(rendered)
    } catch (e) {
      view._resolve_mounted()
      view.render_error(e as SyntaxError)
    }
  }
  if (flushSync == null) {
    mount()
    return
  }
  let unmounted = false
  const unmount = root.unmount.bind(root)
  root.unmount = () => {
    unmounted = true
    unmount()
  }
  queue_mount(() => {
    if (!unmounted && !view.is_destroyed) {
      flushSync(mount)
    }
  })
}

function render_react(view: ReactComponentView, libs: ReactLibs): any {
  if (view.is_destroyed) {
    return null
  }
  if (view.hosts_children) {
    view.renderer = new HostRenderer(view, libs, ReactComponent, target => react_model_proxy(target, libs))
    view.hosted_children = view.renderer.children
    view.child_placement = (_, island) => view.renderer?.islands.get(island)
  }
  if (uses_emotion(libs) && view.use_shadow_dom && view.container != null) {
    view.setup_style_cache()
  }
  const {React, createRoot} = libs
  const {Child} = react_wrappers(libs)
  const Component = component_type(libs)
  view.host_model = react_model_proxy(view, libs, Child)
  const props = {view, host: view.host, model: view.host_model, data: view.model.data, el: view.container}
  const rendered = React.createElement(Component, {...props, key: view_key(view)})
  if (!view.use_shadow_dom) {
    return rendered
  }
  let container
  if (view.model.root_node) {
    container = document.querySelector<HTMLElement>(view.model.root_node)
    if (container == null) {
      container = document.createElement("div")
      container.id = view.model.root_node.replace("#", "")
      document.body.append(container)
    }
    view.render_target = container
  } else if (view.container == null) {
    view._resolve_mounted()
    return null
  } else {
    container = view.container
  }
  const root = createRoot(container)
  mount_root(view, root, rendered, libs.flushSync ?? libs.react_dom?.flushSync)
  return root
}

export namespace ReactComponent {
  export type Attrs = p.AttrsOf<Props>

  export type Props = ReactiveESM.Props & {
    hosted: p.Property<boolean>
    root_node: p.Property<string | null>
    use_shadow_dom: p.Property<boolean>
  }
}

export interface ReactComponent extends ReactComponent.Attrs {}

export class ReactComponent extends ReactiveESM {
  declare properties: ReactComponent.Props
  override sucrase_transforms: Transform[] = ["typescript", "jsx"]

  constructor(attrs?: Partial<ReactComponent.Attrs>) {
    super(attrs)
  }

  get usesMui(): boolean {
    if (this.importmap?.imports) {
      return Object.keys(this.importmap?.imports).some(k => k.startsWith("@mui"))
    }
    return false
  }

  protected get _render_cache_key(): string {
    if (this.bundle) {
      return `react-${this.usesMui}-${this._module_cache_key}`
    }
    // Non-bundled components share one render module per set of React
    // packages, which the import map decides.
    const imports = this.importmap?.imports ?? {}
    const packages = REACT_PACKAGES.map((name) => imports[name] ?? "").join("|")
    return `react-${this.usesMui}-${packages}`
  }

  protected override _render_module(): Promise<any> {
    return this._cached_module(this._render_cache_key, async () => {
      let libs: ReactLibs
      if (this.bundle) {
        const ns = await this._cached_module(this._module_cache_key, () => Promise.resolve(null))
        libs = ns.default
      } else {
        libs = (await this._import_source(react_libs_code(this.usesMui))).default
      }
      return {default: {React: libs.React, emotion: uses_emotion(libs), render: (view: ReactComponentView) => render_react(view, libs)}}
    })
  }

  override compile(): string | null {
    const compiled = super.compile()
    if (this.bundle) {
      return compiled
    } else if (compiled === null || !compiled.includes("React")) {
      return compiled
    }
    return `
import * as React from "react"

${compiled}`
  }

  static override __module__ = "panel.models.esm"

  static {
    this.prototype.default_view = ReactComponentView
    this.define<ReactComponent.Props>(({Bool, Nullable, Str}) => ({
      hosted:     [ Bool, false ],
      root_node:  [ Nullable(Str), null ],
      use_shadow_dom:   [ Bool,    true ],
    }))

    this.override<ReactComponent.Props>({
      render_policy: "manual",
    })
  }
}
