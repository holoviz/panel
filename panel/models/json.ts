import {Enum} from "@bokehjs/core/kinds"
import type * as p from "@bokehjs/core/properties"
import {Markup} from "@bokehjs/models/widgets/markup"
import JSONFormatter from "json-formatter-js"
import {PanelMarkupView} from "./layout"

function open_links_in_new_tab(root: Element): void {
  const links = root instanceof HTMLAnchorElement && root.hasAttribute("href")
    ? [root] : root.querySelectorAll<HTMLAnchorElement>("a[href]")
  for (const link of links) {
    link.target = "_blank"
    link.rel = "noopener noreferrer"
  }
}

export class JSONView extends PanelMarkupView {
  declare model: JSON

  // The formatter adds rows lazily when a node is expanded.
  protected readonly _link_observer = new MutationObserver((mutations) => {
    for (const {addedNodes} of mutations) {
      for (const row of addedNodes) {
        if (row instanceof Element) {
          open_links_in_new_tab(row)
        }
      }
    }
  })

  override connect_signals(): void {
    super.connect_signals()
    const {depth, hover_preview, text, theme} = this.model.properties
    this.on_change([depth, hover_preview, text, theme], () => this.rerender_())
  }

  override remove(): void {
    this._link_observer.disconnect()
    super.remove()
  }

  override render(): void {
    this._link_observer.disconnect()
    super.render()
    const text = this.model.text.replace(/(\r\n|\n|\r)/gm, "")
    let json
    try {
      json = window.JSON.parse(text)
    } catch (err: unknown) {
      this.container.innerHTML = `<b>Invalid JSON:</b> ${err}`
      return
    }
    const config = {hoverPreviewEnabled: this.model.hover_preview, theme: this.model.theme}
    const depth = this.model.depth == null ? Infinity : this.model.depth
    const formatter = new JSONFormatter(json, depth, config)
    const rendered = formatter.render()
    const style = "border-radius: 5px; padding: 10px; width: 100%; height: 100%;"
    if (this.model.theme == "dark") {
      rendered.style.cssText = `background-color: rgb(30, 30, 30);${style}`
    } else {
      rendered.style.cssText = style
    }
    open_links_in_new_tab(rendered)
    this.container.append(rendered)
    this._link_observer.observe(rendered, {childList: true, subtree: true})
  }
}

export const JSONTheme = Enum("dark", "light")

export namespace JSON {
  export type Attrs = p.AttrsOf<Props>
  export type Props = Markup.Props & {
    css: p.Property<string[]>
    depth: p.Property<number | null>
    hover_preview: p.Property<boolean>
    theme: p.Property<typeof JSONTheme["__type__"]>
  }
}

export interface JSON extends JSON.Attrs {}

export class JSON extends Markup {
  declare properties: JSON.Props

  constructor(attrs?: Partial<JSON.Attrs>) {
    super(attrs)
  }

  static override __module__ = "panel.models.markup"

  static {
    this.prototype.default_view = JSONView
    this.define<JSON.Props>(({List, Bool, Int, Nullable, Str}) => ({
      css:           [ List(Str), [] ],
      depth:         [ Nullable(Int),  1 ],
      hover_preview: [ Bool,    false ],
      theme:         [ JSONTheme, "dark" ],
    }))
  }
}
