import {Compartment} from "@codemirror/state"
import {HighlightStyle, syntaxHighlighting} from "@codemirror/language"
import {EditorView} from "@codemirror/view"
import {tags} from "@lezer/highlight"
import palettes from "./themes.json"

// Colors from ace-builds 1.40.1: dark, background, foreground, keyword,
// string, number, comment, function and operator. See dist/bundled/licenses/.
const tokens = ["block-bg", "text", "keyword", "literal-string", "literal-number", "comment", "name-function", "operator"]
const panel = ["var(--code-bg-color, #263238)", "var(--code-text-color, #eeffff)", "#bb80b3",
  "var(--code-literal, #c3e88d)", "#f78c6c", "#546e7a", "#82aaff", "#89ddff"]

// style-mod retains mounted rules for the lifetime of the shadow root.
const themes = new Map()

export function theme(name, rulers) {
  if (!themes.has(name)) themes.set(name, makeTheme(name))
  if (!rulers.length) return themes.get(name)
  const guides = rulers.map(col => `linear-gradient(to right, transparent ${col}ch, color-mix(in srgb, currentColor 20%, transparent) ${col}ch calc(${col}ch + 1px), transparent calc(${col}ch + 1px))`)
  return [themes.get(name), EditorView.contentAttributes.of({style: `background-image: ${guides.join(", ")}`})]
}

function makeTheme(name) {
  const [dark, ...colors] = palettes[name] ?? []
  const [background, foreground, keyword, string, number, comment, func, operator] = tokens.map((token, i) =>
    name === "panel" ? `var(--code-${token}, ${panel[i]})` : colors[i])
  return [
    EditorView.editorAttributes.of({class: `cm-${name}`}),
    syntaxHighlighting(HighlightStyle.define([
      {tag: [tags.keyword, tags.modifier, tags.bool, tags.null], class: "cm-keyword"},
      {tag: [tags.string, tags.regexp, tags.special(tags.string)], class: "cm-string"},
      {tag: tags.number, color: number}, {tag: tags.comment, color: comment, fontStyle: "italic"},
      {tag: tags.variableName, color: foreground},
      {tag: [tags.propertyName, tags.attributeName], color: number},
      {tag: [tags.function(tags.variableName), tags.function(tags.propertyName), tags.typeName, tags.className, tags.tagName, tags.heading], color: func},
      {tag: tags.operator, color: operator},
      {tag: tags.invalid, textDecoration: "underline wavy red"},
      {tag: tags.emphasis, fontStyle: "italic"}, {tag: tags.strong, fontWeight: "bold"},
      {tag: [tags.link, tags.url], color: number, textDecoration: "underline"},
    ])),
    EditorView.theme({
      "&": {height: "100%", fontSize: "14px", color: foreground, backgroundColor: background,
        transition: "background-color 0.02s"},
      ".cm-scroller": {overflow: "auto", fontFamily: "ui-monospace, Menlo, Consolas, monospace",
        colorScheme: name === "panel" ? "inherit" : dark ? "dark" : "light"},
      ".cm-content": {caretColor: "currentColor", backgroundPositionX: "4px"},
      ".cm-cursor": {borderLeftColor: "currentColor"},
      ".cm-gutters": {backgroundColor: background, color: "color-mix(in srgb, currentColor 65%, transparent)", border: "none"},
      ".cm-activeLine, .cm-activeLineGutter": {backgroundColor: "color-mix(in srgb, currentColor 6%, transparent)"},
      ".cm-keyword": {color: keyword}, ".cm-string": {color: string},
      ".pn-ace-marker": {backgroundColor: "rgba(255, 213, 79, 0.3)"},
      ".cm-legacyMarker": {position: "static !important"},
    }, {dark: !!dark}),
  ]
}

// Ace reserves 19px before the number and 14px for folding. Without wrapping
// it sizes the number column to the last row in view, plus one lookahead row.
const gutterWidth = {
  read(view) {
    const {scrollTop, clientHeight} = view.scrollDOM
    const {doc} = view.state
    const bottom = view.lineBlockAtHeight(scrollTop + clientHeight - 1)
    const last = view.lineWrapping ? doc.lines : Math.min(doc.lines, doc.lineAt(bottom.to).number + 1)
    return String(last).length + "ch"
  },
  write(width, view) { view.scrollDOM.style.setProperty("--cm-number-width", width) },
}

export const aceMetrics = [
  EditorView.theme({
    "&.cm-editor": {fontSize: "var(--cm-font-size, 12px)"},
    "&.cm-editor .cm-scroller": {fontFamily: "var(--cm-font-family, monospace)", lineHeight: "normal"},
    ".cm-content": {padding: 0, lineHeight: "1lh"},
    ".cm-line": {padding: "0 4px"},
    // Overlay diagnostics on the left padding so gutter_class spans the whole margin.
    ".cm-gutter-lint": {order: -1, width: "19px", marginRight: "-19px", zIndex: 1},
    ".cm-gutter-lint .cm-lint-marker": {maxWidth: "14px", maxHeight: "14px"},
    ".cm-gutter-lint .cm-gutterElement": {padding: 0, textAlign: "center", background: "none"},
    ".cm-lineNumbers": {width: "calc(19px + round(up, var(--cm-number-width, 2ch), 1px))"},
    ".cm-lineNumbers .cm-gutterElement": {minWidth: 0, padding: 0},
    ".cm-foldGutter": {width: "14px", textAlign: "center"},
  }),
  EditorView.updateListener.of(update => {
    if (update.geometryChanged || update.viewportChanged || update.docChanged) update.view.requestMeasure(gutterWidth)
  }),
  EditorView.domEventHandlers({scroll(_event, view) { view.requestMeasure(gutterWidth) }}),
]

export const scheme = new Compartment()

function channels(color) {
  if (!color) return null
  const rgb = color.match(/^rgba?\((\d+), (\d+), (\d+)(?:, (\d*\.?\d+))?\)$/)
  if (rgb) return [Number(rgb[1]), Number(rgb[2]), Number(rgb[3]), Number(rgb[4] ?? 1)]
  // Convert CSS Color 4 spaces to sRGB before measuring brightness.
  const canvas = document.createElement("canvas")
  canvas.width = canvas.height = 1
  const ctx = canvas.getContext("2d")
  if (!ctx) return null
  // Canvas ignores unsupported colors, leaving the previous fill in place.
  ctx.fillStyle = "transparent"
  ctx.fillStyle = color
  ctx.fillRect(0, 0, 1, 1)
  return ctx.getImageData(0, 0, 1, 1).data
}

export function updateDark(editor) {
  const dom = editor.dom
  const rgb = channels(getComputedStyle(dom).backgroundColor)
  if (!rgb) return
  const dark = rgb[3] !== 0 && rgb[0] * .299 + rgb[1] * .587 + rgb[2] * .114 < 128
  if (dark !== dom.classList.contains("cm-dark")) {
    editor.dispatch({effects: scheme.reconfigure(dark ? [EditorView.darkTheme.of(true), EditorView.editorAttributes.of({class: "cm-dark"})] : [])})
  }
}
