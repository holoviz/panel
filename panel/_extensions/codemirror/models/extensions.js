import * as state from "@codemirror/state"
import * as view from "@codemirror/view"
import * as language from "@codemirror/language"
import * as autocomplete from "@codemirror/autocomplete"
import * as commands from "@codemirror/commands"
import * as search from "@codemirror/search"
import * as lint from "@codemirror/lint"
import * as merge from "@codemirror/merge"
import * as common from "@lezer/common"
import * as highlight from "@lezer/highlight"
import * as lr from "@lezer/lr"
import {completionIcons, prefix, requestID} from "./completion.js"
import {diagnostic} from "./marks.js"

const imports = {
  "@codemirror/state": state, "@codemirror/view": view, "@codemirror/language": language,
  "@codemirror/autocomplete": autocomplete, "@codemirror/commands": commands,
  "@codemirror/search": search, "@codemirror/lint": lint, "@codemirror/merge": merge,
  "@lezer/common": common, "@lezer/highlight": highlight, "@lezer/lr": lr,
}

async function importSource(source) {
  const path = URL.createObjectURL(new Blob([source], {type: "text/javascript"}))
  try {
    return await import(path)
  } finally {
    URL.revokeObjectURL(path)
  }
}

export class ExtensionModules {
  // Preserve fields and facets allocated by the factory for this editor only.
  loaded = new Map()

  async load({url, source}) {
    const key = url ?? source
    if (!this.loaded.has(key)) {
      const module = url ? import(url) : importSource(source)
      this.loaded.set(key, module.then(m => m.default(imports)))
    }
    try {
      return await this.loaded.get(key)
    } catch (error) {
      this.loaded.delete(key)
      console.error("Could not load CodeMirror extension", error)
      return []
    }
  }
}

export function validChanges(changes, length) {
  let end = 0
  if (!Array.isArray(changes)) return false
  for (const change of changes) {
    if (!change || typeof change !== "object") return false
    const {from, to = from, insert = ""} = change
    if (!Number.isInteger(from) || !Number.isInteger(to) || typeof insert !== "string" ||
        from < end || to < from || to > length) return false
    end = to
  }
  return true
}

const plugins = new Map()
const retries = new Map()

export function loadPlugin(model, name) {
  const path = `codemirror/chunks/${name}.js`
  const url = model.esm.files?.[path] ?? new URL(path, import.meta.url).href
  if (!plugins.has(url)) {
    // Extensions must share the editor's state, view and language singletons.
    const attempt = retries.get(url) ?? 0
    // Browsers cache module evaluation errors by URL, including the fragment.
    const source = attempt ? `${url}#retry-${attempt}` : url
    plugins.set(url, import(source).then(m => m.default(id => imports[id])).catch(error => {
      plugins.delete(url)
      retries.set(url, attempt + 1)
      throw error
    }))
  }
  return plugins.get(url)
}

export async function bindings(mode, load) {
  if (mode === "vim") return (await load("vim")).vim()
  if (mode === "emacs") return (await load("emacs")).emacs()
  return []
}

export function selections(selection) {
  const {mainIndex, ranges} = selection
  return [selection.main, ...ranges.filter((_, i) => i !== mainIndex)].map(r => r.toJSON())
}

function completionOptions(items) {
  const options = []
  for (const item of items) {
    if (typeof item?.label !== "string") continue
    const option = {label: item.label}
    for (const field of ["type", "detail", "info", "apply"]) {
      if (typeof item[field] === "string") option[field] = item[field]
    }
    if (Number.isFinite(item.boost)) option.boost = item.boost
    options.push(option)
  }
  if (options.length !== items.length) console.warn("Invalid completion items, expected a string label")
  return options
}

function lintActions(actions, doc) {
  if (!Array.isArray(actions)) return []
  return actions.filter(action => typeof action?.name === "string" &&
    (action.insert === undefined || typeof action.insert === "string")).map(({name, insert = ""}) => ({
    name, apply(target, from, to) {
      if (!target.state.readOnly && target.state.doc === doc) target.dispatch({changes: {from, to, insert}})
    },
  }))
}

export class Requests {
  pending = new Map()

  constructor(model) { this.model = model }

  cancel(kind) {
    for (const [name, {resolve}] of this.pending) {
      if (kind && kind !== name) continue
      resolve(null)
      this.pending.delete(name)
    }
  }

  reply({request, result}) {
    for (const [kind, pending] of this.pending) {
      if (pending.request !== request) continue
      this.pending.delete(kind)
      pending.resolve(result)
    }
  }

  request(kind, editorState, pos, key = null) {
    this.pending.get(kind)?.resolve(null)
    const request = requestID()
    return new Promise(resolve => {
      this.pending.set(kind, {request, resolve})
      this.model.send_msg({action: "request", kind, request, pos, key, revision: this.model._revision,
        selections: selections(editorState.selection), prefix: prefix(editorState, pos)})
    })
  }

  extensions() {
    const {debounce, _providers: providers} = this.model
    const options = {...completionIcons, activateOnTypingDelay: debounce, interactionDelay: 0}
    if (providers.completion_source) {
      options.override = [async context => {
        const word = prefix(context.state, context.pos)
        if (!word && !context.explicit) return null
        context.addEventListener("abort", () => this.cancel("completion_source"), {onDocChange: true})
        const options = await this.request("completion_source", context.state, context.pos)
        if (options == null || context.aborted) return null
        if (!Array.isArray(options)) {
          console.warn("Invalid completion response, expected an array")
          return null
        }
        return {from: context.pos - word.length, options: completionOptions(options)}
      }]
    }
    const result = [autocomplete.autocompletion(options)]
    if (providers.linter) {
      result.push(lint.lintGutter(), lint.linter(async editor => {
        const doc = editor.state.doc
        const items = await this.request("linter", editor.state, editor.state.selection.main.head)
        if (editor.state.doc !== doc || !Array.isArray(items)) return []
        const valid = items.filter(item => Number.isInteger(item?.from) && Number.isInteger(item.to) &&
          item.from >= 0 && item.from <= item.to && item.to <= doc.length)
        return valid.map(({from, to, severity, message, actions}) =>
          diagnostic(from, to, severity, message, lintActions(actions, doc)))
      }, {delay: debounce}))
    }
    if (providers.hover) {
      result.push(view.hoverTooltip(async (editor, pos) => {
        const text = await this.request("hover", editor.state, pos)
        if (text == null || text === "") return null
        if (typeof text !== "string") {
          console.warn("Invalid hover response, expected plain text")
          return null
        }
        return {pos, create() {
          const dom = document.createElement("div")
          dom.textContent = text
          return {dom}
        }}
      }, {hoverTime: debounce}))
    }
    result.push(state.Prec.highest(view.keymap.of(providers.keys.map(key => ({
      key, run: editor => {
        if (editor.state.readOnly) return false
        this.request("key", editor.state, editor.state.selection.main.head, key).then(changes => {
          if (changes == null || editor.state.readOnly) return
          if (!validChanges(changes, editor.state.doc.length)) return console.warn("Invalid change list from key binding")
          editor.dispatch({changes, annotations: commands.isolateHistory.of("full")})
        })
        return true
      },
    })))))
    return result
  }
}
