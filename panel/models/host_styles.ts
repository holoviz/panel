import {apply_styles, compose_stylesheet} from "@bokehjs/core/css"
import type {CSSStyles} from "@bokehjs/core/css"
import {entries} from "@bokehjs/core/util/object"
import {GlobalImportedStyleSheet, GlobalInlineStyleSheet, ImportedStyleSheet, InlineStyleSheet, StyleSheet} from "@bokehjs/models/dom/stylesheets"
import type {LayoutDOM, DOMBoxSizing} from "@bokehjs/models/layouts/layout_dom"

import {resource_url} from "./resources"
import {ReactiveESM} from "./reactive_esm"
import {flex_style} from "./component_host"
import type {ChildOptions} from "./component_host"

function sizing(model: LayoutDOM): DOMBoxSizing {
  const {align, width, height, sizing_mode} = model
  let {width_policy, height_policy, aspect_ratio} = model
  switch (sizing_mode) {
    case null: case "inherit": break
    case "fixed": width_policy = height_policy = "fixed"; break
    case "stretch_both": case "scale_both": width_policy = height_policy = "max"; break
    case "stretch_width": width_policy = "max"; break
    case "stretch_height": height_policy = "max"; break
    case "scale_width": width_policy = "max"; height_policy = "min"; break
    case "scale_height": width_policy = "min"; height_policy = "max"; break
  }
  if (sizing_mode?.startsWith("scale_") === true) { aspect_ratio ??= "auto" }
  const [halign, valign] = align === "auto" ? [] : Array.isArray(align) ? align : [align, align]
  return {width_policy, height_policy, width, height, halign, valign, aspect_ratio}
}

function px(value: number): string { return `${value}px` }

function dimension(policy: string, value: number | null, margin: number): string {
  if (policy === "max") { return margin !== 0 ? `calc(100% - ${margin}px)` : "100%" }
  if (policy === "min") { return "min-content" }
  return policy === "fit" || value == null ? "fit-content" : px(value)
}

const declaration = document.createElement("div").style

// CSSOM rejects a priority embedded in the value passed to setProperty.
const important = /\s*!\s*important\s*$/i
const writer = {
  setProperty(key: string, value: string) {
    if (important.test(value)) {
      declaration.setProperty(key, value.replace(important, ""), "important")
    } else {
      declaration.setProperty(key, value)
    }
  },
  removeProperty: (key: string) => declaration.removeProperty(key),
} as CSSStyleDeclaration

export function style_box(el: HTMLElement, previous: Record<string, string>, model: LayoutDOM, {direction, style}: ChildOptions, extra?: CSSStyles): boolean {
  const box = sizing(model)
  const {width_policy: x, height_policy: y, width, height, aspect_ratio} = box
  const {margin, min_width, min_height, max_width, max_height} = model
  const margins = Array.isArray(margin) ? margin : [margin ?? 0]
  const [top, right = top, bottom = top, left = right] = margins
  const styles: CSSStyles = {
    position: "relative", box_sizing: "border-box",
    width: dimension(x, width, left + right), height: dimension(y, height, top + bottom),
    min_width: min_width == null ? null : px(min_width), min_height: min_height == null ? null : px(min_height),
    max_width: max_width != null ? px(max_width) : direction != null && x !== "fixed" ? "100%" : null,
    max_height: max_height != null ? px(max_height) : direction != null && y !== "fixed" ? "100%" : null,
    "--pn-margin": margins.map(px).join(" "),
  }
  if (aspect_ratio != null) {
    const ratio = aspect_ratio === "auto" ? width != null && height != null ? width / height : null : aspect_ratio
    styles.aspect_ratio = String(ratio ?? "auto")
    if (x !== y) {
      if (x === "max" || x === "fixed") { styles.height = "auto" } else { styles.width = "auto" }
    } else if (ratio != null && x !== "fixed") {
      styles[ratio >= 1 ? "height" : "width"] = "auto"
    }
  }
  if (direction != null) {
    const {align_self, ...flex} = flex_style(box, direction)
    Object.assign(styles, flex, {"--pn-align": align_self ?? "auto"})
  }
  declaration.cssText = ""
  apply_styles(writer, Object.assign(styles, extra, style))
  apply_styles(writer, model.styles)
  for (const [key, value] of entries(model.css_variables)) {
    if (typeof value === "string") { declaration.setProperty(`--${key}`, value) }
  }
  if (!model.visible) { declaration.display = "none" }
  let changed = false
  for (const key in previous) {
    if (declaration.getPropertyValue(key) === "") {
      el.style.removeProperty(key)
      delete previous[key]
      changed = true
    }
  }
  for (const key of declaration) {
    const value = declaration.getPropertyValue(key)
    const priority = declaration.getPropertyPriority(key)
    const css = priority !== "" ? `${value} !important` : value
    if (previous[key] !== css) {
      el.style.setProperty(key, value, priority)
      previous[key] = css
      changed = true
    }
  }
  return changed
}

// The box is both the host and the container of a component, and a scoped
// selector does not match the element it is scoped to by itself.
function own_class(name: string): RegExp {
  return new RegExp(`\\.${CSS.escape(name)}(?![\\w-]|:where\\(:not\\()(?=[^{}]*\\{)`, "g")
}

// Outside a hosted tree that class sits inside the host, so :host(.name) skips it.
function host_classes(selector: string): string {
  return selector.replace(/\.(-?[_a-zA-Z][\w-]*)/g, '$&:where(:not([data-pn-class="$1"]))')
}

function scoped(css: string, selector: string, name?: string, layer = false): string {
  const scope = "CSSScopeRule" in window
  const root = selector === ":host"
  const host = scope ? ":scope" : "&"
  const arg = root ? ":host" : ":is"
  const hosted = css.replace(/:host\b(?:\(((?:[^()]|\([^()]*\))*)\))?/g, (_, inner) => (
    inner == null ? host : `${host}${arg}(${root ? inner : host_classes(inner)})`
  ))
  const body = name == null ? hosted : hosted.replace(own_class(name), `:is(${host}, :where(${host}) $&)`)
  // These rules cannot live inside a style or scope rule.
  const outer: string[] = []
  let inner = body
  if (/@(import|font-face|(?:-webkit-)?keyframes|property)\b/i.test(body)) {
    const sheet = new CSSStyleSheet()
    sheet.replaceSync(body.replace(/@import\s+[^;]+;/gi, rule => { outer.push(rule); return "" }))
    const rules = []
    for (const rule of sheet.cssRules) {
      if (/^@(font-face|(?:-webkit-)?keyframes|property)\b/i.test(rule.cssText)) { outer.push(rule.cssText) } else { rules.push(rule.cssText) }
    }
    inner = rules.join("\n")
  }
  const prefix = scope ? `@scope (${selector}) to ([data-pn-host], .child-wrapper)` : selector
  const rules = `${prefix} { ${inner} }`
  return `${outer.join("\n")}\n${layer ? `@layer pn-bundle { ${rules} }` : rules}`
}

// Bokeh caches one global DOM sheet per model, even across host roots.
const global_counts = new WeakMap<StyleSheet, number>()
let next_sheet = 0

type Sheet = {id: string, el: HTMLStyleElement, count: number, done?: () => void}

export class HostStyles {
  private readonly base = document.baseURI
  private readonly sheets = new Map<string, Sheet>()

  constructor(private readonly begin: () => () => void) {}

  install(root: ShadowRoot | HTMLHeadElement, el: HTMLElement, model: LayoutDOM, class_name: string | null, bundle?: string | null, imported = false): () => void {
    const keys: (string | StyleSheet)[] = []
    const ids: string[] = []
    const install = (css: string, path?: string, layer = false) => {
      const url = path == null ? null : new URL(resource_url(path), this.base).href
      const shadow_host = root instanceof ShadowRoot && root.host === el
      // Only inline rules, so that components keep sharing imported bundles.
      const name = !shadow_host && url == null && class_name != null && own_class(class_name).test(css) ? class_name : undefined
      const key = (shadow_host ? "root:" : `child:${name ?? ""}:`) + (layer ? "layer:" : "") + (url ?? css)
      let sheet = this.sheets.get(key)
      if (sheet == null) {
        const id = `s${next_sheet++}`
        const style = document.createElement("style")
        const selector = shadow_host ? ":host" : `[data-pn-css~="${id}"]`
        sheet = {el: style, id, count: 0}
        this.sheets.set(key, sheet)
        root.append(style)
        if (url == null) {
          style.textContent = scoped(css, selector, name, layer)
        } else {
          const done = sheet.done = this.begin()
          fetch(url).then(response => {
            if (!response.ok) { throw new Error(response.statusText) }
            return response.text()
          }).then(text => {
            const absolute = text.replace(/url\(\s*(?:"([^"]+)"|'([^']+)'|([^()'"\s]+))\s*\)/gi, (match, double, single, bare) => {
              const path = double ?? single ?? bare
              if (/^(?:#|[a-z][a-z0-9+.-]*:|\/\/)/i.test(path) || !URL.canParse(path, url)) { return match }
              return `url("${new URL(path, url).href}")`
            })
            style.textContent = scoped(absolute, selector, undefined, layer)
          }).catch(error => console.warn(`Could not load stylesheet ${url}`, error)).finally(done)
        }
      }
      sheet.count++
      keys.push(key)
      ids.push(sheet.id)
    }
    // A scoped rule beats an unscoped one of equal specificity, whatever their
    // order. The layer keeps a bundle below the styles a component renders.
    if (bundle != null && bundle !== "") { install(imported ? "" : bundle, imported ? bundle : undefined, model instanceof ReactiveESM) }
    for (const source of model.stylesheets) {
      if (source instanceof GlobalImportedStyleSheet || source instanceof GlobalInlineStyleSheet) {
        const count = global_counts.get(source) ?? 0
        if (count === 0) { source.underlying().install(document.head) }
        global_counts.set(source, count + 1)
        keys.push(source)
      } else if (source instanceof ImportedStyleSheet) {
        install("", source.url)
      } else if (source instanceof InlineStyleSheet) {
        install(source.css)
      } else if (!(source instanceof StyleSheet)) {
        install(typeof source === "string" ? source : compose_stylesheet(source))
      }
    }
    if (ids.length > 0) { el.dataset.pnCss = ids.join(" ") } else { delete el.dataset.pnCss }
    return () => {
      for (const key of keys) {
        if (typeof key !== "string") {
          const count = global_counts.get(key)! - 1
          if (count === 0) {
            global_counts.delete(key)
            key.underlying().uninstall()
          } else {
            global_counts.set(key, count)
          }
          continue
        }
        const sheet = this.sheets.get(key)!
        if (--sheet.count === 0) {
          this.sheets.delete(key)
          sheet.el.remove()
          sheet.done?.()
        }
      }
    }
  }
}
