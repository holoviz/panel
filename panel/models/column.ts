import {ModelEvent, server_event} from "@bokehjs/core/bokeh_events"
import {div} from "@bokehjs/core/dom"
import type * as p from "@bokehjs/core/properties"
import type {Attrs} from "@bokehjs/core/types"
import type {EventCallback} from "@bokehjs/model"
import {Column as BkColumn, ColumnView as BkColumnView} from "@bokehjs/models/layouts/column"
import {LayoutDOMView} from "@bokehjs/models/layouts/layout_dom"

import {discard_if_removed} from "./layout"

export class ScrollButtonClick extends ModelEvent {
  static {
    this.prototype.event_name = "scroll_button_click"
  }
}

@server_event("scroll_to")
export class ScrollToEvent extends ModelEvent {
  constructor(readonly model: Column, readonly index: any) {
    super()
    this.index = index
    this.origin = model
  }

  protected override get event_values(): Attrs {
    return {model: this.origin, index: this.index}
  }

  static override from_values(values: object) {
    const {model, index} = values as {model: Column, index: any}
    return new ScrollToEvent(model, index)
  }
}

export const SCROLL_CLASSES = [
  "scroll", "scroll-horizontal", "scroll-vertical",
  "scrollable", "scrollable-horizontal", "scrollable-vertical",
]

export class ColumnView extends BkColumnView {
  declare model: Column
  _updating: boolean = false
  protected _stylesheet_listener: boolean = false
  protected _initial_scroll_pending: boolean = false
  protected _auto_scroll_pending: boolean = false

  scroll_down_button_el: HTMLElement

  override connect_signals(): void {
    super.connect_signals()

    const {children, scroll_position, scroll_button_threshold} = this.model.properties

    this.on_change(children, () => this.trigger_auto_scroll())
    this.on_change(scroll_position, () => this.scroll_to_position())
    this.on_change(scroll_button_threshold, () => this.toggle_scroll_button())
    this.model.on_event(ScrollToEvent, (event: ScrollToEvent) => this.scroll_to_index(event.index))
  }

  // The css classes of the scroll options (`_SCROLL_MAPPING`), not any class
  // that happens to start with "scroll".
  get is_scroll_container(): boolean {
    return this.model.css_classes.some((cls) => SCROLL_CLASSES.includes(cls))
  }

  get distance_from_latest(): number {
    return this.el.scrollHeight - this.el.scrollTop - this.el.clientHeight
  }

  scroll_to_index(index: number): void {
    if (index === null) {
      return
    }

    if (index >= this.model.children.length) {
      console.warn(`Invalid scroll index: ${index}`)
      return
    }

    // Get the child view at the specified index
    const childView = this.child_views[index]
    if (!childView) {
      console.warn(`Child view not found for index: ${index}`)
      return
    }

    // Get the top position of the child element relative to the column
    const childEl = childView.el
    const childRect = childEl.getBoundingClientRect()
    const columnRect = this.el.getBoundingClientRect()
    const relativeTop = childRect.top - columnRect.top + this.el.scrollTop

    // Scroll to the child's position
    this.model.scroll_position = Math.round(relativeTop)
  }

  scroll_to_position(): void {
    if (this._updating) {
      return
    }
    requestAnimationFrame(() => {
      this.el.scrollTo({top: this.model.scroll_position, behavior: "instant"})
      if (this.is_scroll_container && getComputedStyle(this.el).overflowY === "visible") {
        this._initial_scroll_pending = true
      }
    })
  }

  scroll_to_latest(scroll_limit: number | null = null): void {
    if (scroll_limit !== null) {
      const within_limit = this.distance_from_latest <= scroll_limit
      if (!within_limit) {
        return
      }
    }

    requestAnimationFrame(() => {
      const latest = Math.round(this.el.scrollHeight)
      // A scroll_position that did not change emits no event to scroll on
      this.el.scrollTo({top: latest, behavior: "instant"})
      this.model.scroll_position = latest
    })
  }

  trigger_auto_scroll(): void {
    const limit = this.model.auto_scroll_limit
    if (limit == 0) {
      this._auto_scroll_pending = false
      return
    }
    this._auto_scroll_pending = this.distance_from_latest <= limit
  }

  record_scroll_position(): void {
    this._updating = true
    this.model.scroll_position = Math.round(this.el.scrollTop)
    this._updating = false
  }

  toggle_scroll_button(): void {
    const threshold = this.model.scroll_button_threshold
    if (!this.scroll_down_button_el || threshold === 0) {
      return
    }
    const exceeds_threshold = this.distance_from_latest >= threshold
    this.scroll_down_button_el.classList.toggle("visible", exceeds_threshold)
  }

  override _update_layout(): void {
    super._update_layout()

    const is_scrollable = this.model.css_classes.some(cls =>
      ["scroll", "scrollable", "scrollable-vertical"].includes(cls),
    )
    for (const view of this.child_views) {
      if (!(view instanceof LayoutDOMView)) {
        continue
      }
      if (is_scrollable) {
        view.parent_style.append(":host", {maxHeight: "none"})
      }
    }
  }

  override render(): void {
    super.render()
    this.scroll_down_button_el = div({class: "scroll-button"})
    this.shadow_el.appendChild(this.scroll_down_button_el)
    this.el.addEventListener("scroll", () => {
      this.record_scroll_position()
      this.toggle_scroll_button()
    })
    this.scroll_down_button_el.addEventListener("click", () => {
      this.scroll_to_latest()
      this.model.trigger_event(new ScrollButtonClick())
    })
    if (!this._stylesheet_listener) {
      this._stylesheet_listener = true
      // Scrolling is a no-op until the stylesheets making it scrollable load.
      this.shadow_el.addEventListener("load", (event) => {
        if (event.target instanceof HTMLLinkElement && this._initial_scroll_pending) {
          this._apply_initial_scroll()
        }
      }, true)
    }
  }

  _apply_initial_scroll(): void {
    if (this.model.scroll_position) {
      this.scroll_to_position()
    }
    if (this.model.view_latest) {
      this.scroll_to_latest()
    }
    this._initial_scroll_pending = this.is_scroll_container && getComputedStyle(this.el).overflowY === "visible"
  }

  // Old views are removed before their replacements are built, and the browser
  // clamps the scroll position if the page gets shorter in between.
  protected _reserve_removed(): HTMLElement[] {
    const models = new Set(this.child_models)
    const spacers: HTMLElement[] = []
    for (const [model, {el}] of this._child_views) {
      if (models.has(model) || el.offsetHeight === 0) {
        continue
      }
      const spacer = div({style: {flex: "none", height: `${el.offsetHeight}px`, margin: getComputedStyle(el).margin}})
      el.before(spacer)
      spacers.push(spacer)
    }
    return spacers
  }

  override async update_children(): Promise<void> {
    const spacers = this._reserve_removed()
    try {
      await this._replace_children()
    } finally {
      spacers.forEach((spacer) => spacer.remove())
    }
  }

  protected async _replace_children(): Promise<void> {
    const created = await this.build_child_views()
    if (discard_if_removed(this, created)) {
      return
    }
    const created_views = new Set(created)

    // Find index up to which the order of the existing views
    // matches the order of the new views. This allows us to
    // skip re-inserting the views up to this point
    const current_views = Array.from(this.shadow_el.children).flatMap(el => {
      const view = this.child_views.find(view => view.el === el)
      return view === undefined ? [] : [view]
    })
    let matching_index = null
    for (let i = 0; i < current_views.length; i++) {
      if (current_views[i] === this.child_views[i]) {
        matching_index = i
      } else {
        break
      }
    }

    // Since appending to a DOM node will move the node to the end if it has
    // already been added appending all the children in order will result in
    // correct ordering.
    for (let i = 0; i < this.child_views.length; i++) {
      const view = this.child_views[i]
      const is_new = created_views.has(view)
      // this.shadow_el is needed for Bokeh < 3.7.0 as this.self_target is not defined
      // can be removed when our minimum version is Bokeh 3.7.0
      // https://github.com/holoviz/panel/pull/7948
      const target = view.rendering_target() ?? this.self_target ?? this.shadow_el
      if (is_new) {
        view.render_to(target)
      } else if (matching_index === null || i > matching_index) {
        target.append(view.el)
      }
    }

    this.r_after_render()
    this._update_children()
    this.invalidate_layout()
    if (this._auto_scroll_pending) {
      this._auto_scroll_pending = false
      // A new child may only get its final size a frame later.
      requestAnimationFrame(() => this.scroll_to_latest())
    }
  }

  override after_render(): void {
    super.after_render()
    this._initial_scroll_pending = true
    requestAnimationFrame(() => {
      this._apply_initial_scroll()
      this.toggle_scroll_button()
    })
  }
}

export namespace Column {
  export type Attrs = p.AttrsOf<Props>
  export type Props = BkColumn.Props & {
    scroll_position: p.Property<number>
    scroll_index: p.Property<number | null>
    auto_scroll_limit: p.Property<number>
    scroll_button_threshold: p.Property<number>
    view_latest: p.Property<boolean>
  }
}

export interface Column extends Column.Attrs { }

export class Column extends BkColumn {
  declare properties: Column.Props

  constructor(attrs?: Partial<Column.Attrs>) {
    super(attrs)
  }

  static override __module__ = "panel.models.layout"

  static {
    this.prototype.default_view = ColumnView

    this.define<Column.Props>(({Int, Bool, Nullable}) => ({
      auto_scroll_limit: [Int, 0],
      scroll_button_threshold: [Int, 0],
      scroll_index: [Nullable(Int), null],
      scroll_position: [Int, 0],
      view_latest: [Bool, false],
    }))
  }

  on_click(callback: EventCallback<ScrollButtonClick>): void {
    this.on_event(ScrollButtonClick, callback)
  }
}
