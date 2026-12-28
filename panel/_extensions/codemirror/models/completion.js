import {CompletionContext, autocompletion, closeCompletion, completeAnyWord} from "@codemirror/autocomplete"
import {EditorState, Prec, StateEffect, StateField} from "@codemirror/state"
import {EditorView, keymap, showTooltip} from "@codemirror/view"
import {normalizeLanguage} from "./languages.js"

// CodeMirror's default icons are font glyphs, some outside common system fonts.
const paths = {
  function: "M10 2H8Q6 2 6 5V11Q6 14 4 14H2M3 7H9M10 10L14 14M14 10L10 14",
  class: "M8 1L14 4.5V11.5L8 15L2 11.5V4.5ZM2 4.5L8 8L14 4.5M8 8V15",
  interface: "M2 3H14V13H2ZM2 6H14M6 6V13",
  variable: "M4 3Q0 8 4 13M12 3Q16 8 12 13M6 6L10 10M10 6L6 10",
  constant: "M11 5A5 5 0 1 0 11 11M10 8H15",
  type: "M3 5V3H13V5M8 3V13M6 13H10",
  enum: "M2 4H3M2 8H3M2 12H3M6 4H14M6 8H14M6 12H14",
  property: "M2 4H14V12H2ZM6 4V12M9 8H11",
  keyword: "M8 6A3 3 0 1 1 2 6A3 3 0 1 1 8 6ZM7 8L13 14M10 11L12 9M12 13L14 11",
  namespace: "M2 4H6L8 6H14V13H2Z",
  text: "M2 4H14M2 8H12M2 12H9",
}
paths.method = paths.function

function completionIcon({type}) {
  const kind = type?.split(/\s+/).find(name => Object.hasOwn(paths, name)) ?? "text"
  const icon = document.createElement("span")
  icon.className = `cm-completionIcon cm-completionIcon-${kind}`
  icon.setAttribute("aria-hidden", "true")
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg")
  svg.setAttribute("viewBox", "0 0 16 16")
  const path = document.createElementNS(svg.namespaceURI, "path")
  path.setAttribute("d", paths[kind])
  svg.append(path)
  icon.append(svg)
  return icon
}

export const completionIcons = {icons: false, addToOptions: [{position: 20, render: completionIcon}]}

// randomUUID is unavailable on HTTP origins other than localhost.
export function requestID() {
  return crypto.getRandomValues(new Uint32Array(4)).join("-")
}

export function prefix(state, pos) {
  const line = state.doc.lineAt(pos)
  return line.text.slice(0, pos - line.from).match(/[\p{L}\p{N}_$]+$/u)?.[0] ?? ""
}

function keywords(view, pos, model) {
  if (normalizeLanguage(model.language) === "python") return model.esm_constants.python_keywords.map(value => ({value, meta: "keyword"}))
  const context = new CompletionContext(view.state, pos, false, view)
  const words = new Set()
  for (const source of view.state.languageDataAt("autocomplete", pos)) {
    const options = typeof source === "function" ? source(context)?.options : source
    for (const option of options ?? []) {
      if (option.type === "keyword" && typeof option.apply !== "function") words.add(option.label)
    }
  }
  return [...words].map(value => ({value, meta: "keyword"}))
}

const show = StateEffect.define()
const popup = StateField.define({
  create: () => null,
  update(current, tr) {
    const effect = tr.effects.find(e => e.is(show))
    if (effect) return effect.value
    return tr.docChanged || tr.selection ? null : current
  },
  provide: field => showTooltip.from(field),
})

// Ace offers keywords immediately, even while Python is busy. Keep just
// one request alive and retry the latest prefix once its reply arrives.
export class Suggestions {
  constructor(model) {
    this.model = model
    this.cancel()
  }

  cancel() {
    this.pending = null
    this.items = []
    this.index = 0
  }

  close(view) {
    this.cancel()
    if (view.state.field(popup, false)) view.dispatch({effects: show.of(null)})
    closeCompletion(view)
  }

  extension() {
    if (this.model.completions == null) return [autocompletion({...completionIcons, activateOnTyping: false, interactionDelay: 0}),
      EditorState.languageData.of(() => [{autocomplete: completeAnyWord}])]
    const move = by => view => {
      if (!this.items.length) return false
      this.index = (this.index + by + this.items.length) % this.items.length
      this.display(view)
      return true
    }
    return [popup, EditorView.updateListener.of(update => {
      if (!update.docChanged && !update.selectionSet && !update.focusChanged) return
      const view = update.view
      if (!view.hasFocus || view.state.readOnly || !update.transactions.some(t => t.isUserEvent("input") || t.isUserEvent("delete"))) {
        this.cancel()
        if (view.state.field(popup)) queueMicrotask(() => this.close(view))
        return
      }
      this.refresh(view)
    }), Prec.highest(keymap.of([
      {key: "ArrowDown", run: move(1)}, {key: "ArrowUp", run: move(-1)},
      {key: "Enter", run: view => this.accept(view)}, {key: "Tab", run: view => this.accept(view)},
      {key: "Escape", run: view => {
        if (!view.state.field(popup)) return false
        this.close(view)
        return true
      }},
      {key: "Ctrl-Space", run: view => {
        if (view.state.readOnly) return false
        this.refresh(view, true)
        return true
      }},
    ]))]
  }

  refresh(view, explicit = false, result = null) {
    const pos = view.state.selection.main.head
    const word = prefix(view.state, pos)
    if (!word && !explicit) return this.cancel()
    const items = this.model.completions
    const choices = result ?? (Array.isArray(items) ? items : [])
    const lower = word.toLowerCase()
    const matches = [], seen = new Set()
    for (const item of [...choices, ...keywords(view, pos, this.model)]) {
      if (seen.has(item.value) || !item.value.toLowerCase().startsWith(lower)) continue
      seen.add(item.value)
      matches.push(item)
      if (matches.length === 100) break
    }
    // Hide an exact keyword without cancelling the request for longer matches.
    if (matches.length === 1 && matches[0].value === word) matches.length = 0
    if (items === "python" && !result && !this.pending) {
      const request = requestID()
      this.pending = {request, word}
      this.model.send_msg({action: "complete", request, prefix: word})
    }
    // Keep the current choices usable until the explicit refresh replies.
    if (explicit && this.pending && view.state.field(popup)) return
    this.items = matches
    this.index = 0
    const state = view.state
    queueMicrotask(() => {
      if (view.state !== state) return
      if (this.items.length) this.display(view)
      else if (state.field(popup)) view.dispatch({effects: show.of(null)})
    })
  }

  reply(view, data) {
    if (this.pending?.request !== data.request) return
    const {word} = this.pending
    this.pending = null
    const current = prefix(view.state, view.state.selection.main.head)
    this.refresh(view, current === word, current === word ? data.items : null)
  }

  accept(view) {
    if (!this.items.length || view.state.readOnly) return false
    const pos = view.state.selection.main.head
    const from = pos - prefix(view.state, pos).length
    const insert = this.items[this.index].value
    this.cancel()
    view.dispatch({changes: {from, to: pos, insert}, selection: {anchor: from + insert.length}, userEvent: "complete"})
    return true
  }

  display(view) {
    const pos = view.state.selection.main.head
    const create = () => {
      const dom = document.createElement("div")
      dom.className = "cm-suggestions"
      dom.setAttribute("role", "listbox")
      this.items.forEach(({value, meta}, i) => {
        const option = document.createElement("div")
        option.setAttribute("role", "option")
        option.setAttribute("aria-selected", i === this.index)
        option.textContent = value
        if (meta) {
          const detail = document.createElement("small")
          detail.textContent = meta
          option.append(detail)
        }
        option.onmousedown = e => { e.preventDefault(); this.index = i; this.accept(view) }
        dom.append(option)
      })
      return {dom, mount: () => dom.children[this.index]?.scrollIntoView({block: "nearest"})}
    }
    view.dispatch({effects: show.of({pos: pos - prefix(view.state, pos).length, create})})
  }
}
