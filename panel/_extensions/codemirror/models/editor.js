import {Annotation, Compartment, countColumn, EditorSelection, EditorState, Prec, Transaction} from "@codemirror/state"
import {EditorView, drawSelection, highlightActiveLine, highlightActiveLineGutter, keymap, lineNumbers, placeholder, tooltips} from "@codemirror/view"
import {bracketMatching, foldGutter, foldKeymap, indentUnit} from "@codemirror/language"
import {defaultKeymap, history, historyKeymap, indentLess, indentMore, insertTab, isolateHistory} from "@codemirror/commands"
import {acceptCompletion, closeBrackets, closeBracketsKeymap} from "@codemirror/autocomplete"
import {closeSearchPanel, searchKeymap} from "@codemirror/search"
import {MergeView, unifiedMergeView} from "@codemirror/merge"
import controls from "./controls.js"
import {createLanguages, detect, language} from "./languages.js"
import {aceMetrics, scheme, theme, updateDark} from "./theme.js"
import {annotations, cursor, markers, movingMarks, offset, readMarks, replaceMarks, setAnnotations} from "./marks.js"
import {Suggestions} from "./completion.js"
import {bindings, loadPlugin, ExtensionModules, Requests, selections, validChanges} from "./extensions.js"

const options = new Compartment(), syntax = new Compartment(), custom = new Compartment()
const keyboard = new Compartment(), colors = new Compartment()
const rows = new Compartment(), diagnostics = new Compartment()
const largeDocument = 200_000
const instances = new WeakMap()
const mirrored = Annotation.define()

function selection(doc, model) {
  if (model.cursor) return EditorSelection.single(offset(doc, model.cursor))
  const ranges = model.selections.map(({anchor, head = anchor}) =>
    EditorSelection.range(Math.min(anchor, doc.length), Math.min(head, doc.length)))
  return EditorSelection.create(model.multiple_selections ? ranges : ranges.slice(0, 1))
}

function indent(view) {
  const {state} = view
  if (state.readOnly) return false
  if (acceptCompletion(view)) return true
  if (state.selection.ranges.some(range => !range.empty)) return indentMore(view)
  if (state.facet(indentUnit) === "\t") return insertTab(view)
  const changes = state.changeByRange(({head}) => {
    const line = state.doc.lineAt(head)
    const col = countColumn(line.text, state.tabSize, head - line.from)
    const insert = " ".repeat(state.tabSize - col % state.tabSize)
    return {changes: {from: head, insert}, range: EditorSelection.cursor(head + insert.length)}
  })
  view.dispatch({...changes, scrollIntoView: true, userEvent: "input.indent"})
  return true
}

const keyNames = {return: "Enter", esc: "Escape", del: "Delete", up: "ArrowUp", down: "ArrowDown",
  left: "ArrowLeft", right: "ArrowRight", ins: "Insert"}
for (const name of ["Enter", "Escape", "Delete", "ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight",
  "PageUp", "PageDown", "Space", "Tab", "Backspace", "Home", "End", "Insert"]) keyNames[name.toLowerCase()] = name

function shortcutKeys(keys) {
  if (!keys) return []
  const stroke = key => key.replace(/command-/gi, "Meta-").replace(/option-/gi, "Alt-")
    .replace(/[^-]+$/, name => keyNames[name.toLowerCase()] ?? (/^f\d+$/i.test(name) ? name.toUpperCase() : name.toLowerCase()))
  return keys.split("|").map(key => key.trim().split(" ").map(stroke).join(" "))
}

export {diagnostics} from "./marks.js"
export {language as activeLanguage} from "@codemirror/language"

export function render({model, data, el, view}) {
  const load = name => loadPlugin(model, name)
  const languages = createLanguages(load)
  if (!instances.has(data)) {
    instances.set(data, new Set())
    if (model.filename && model.esm_constants.detect_filename) model.language = detect(model.filename, languages)
  }
  const editors = instances.get(data)
  const legacy = "cursor" in data.properties
  const diff = "original" in data.properties
  const modules = new ExtensionModules()
  const requests = new Requests(model)
  const suggestions = new Suggestions(model)
  view.suggestions = suggestions
  let editor, merge, removed = false, writing = false, receiving = false, committing = false
  let languageId = 0, moduleId = 0, keymapId = 0, timer
  const root = el.getRootNode()
  const host = document.createElement("div")
  host.setAttribute("role", "group")
  host.className = "cm-host"
  host.style.cssText = "height:100%; min-width:0; overflow:hidden"
  const overlay = document.createElement("div")
  // A manual popover lives in the top layer but inherits shadow-root styles.
  overlay.className = "cm-overlay"
  overlay.setAttribute("popover", "manual")
  overlay.style.cssText = "position:fixed;inset:0 auto auto 0;width:0;height:0;overflow:visible;padding:0;border:none;margin:0"
  const observer = new MutationObserver(() => {
    if (!overlay.isConnected || !overlay.showPopover) return
    if (overlay.querySelector(".cm-tooltip") && !overlay.matches(":popover-open")) overlay.showPopover()
    else if (!overlay.querySelector(".cm-tooltip") && overlay.matches(":popover-open")) overlay.hidePopover()
  })
  observer.observe(overlay, {childList: true, subtree: true})
  const style = document.createElement("style")
  style.textContent = controls
  el.append(style, host, overlay)
  const notice = document.createElement("div")
  notice.className = "cm-readonly"
  notice.setAttribute("role", "status")
  notice.textContent = "Editing is disabled"

  function publish(changes, sync = true) {
    writing = true
    try { data.setv(changes, {sync}) } finally { writing = false }
  }

  function syncText(update, commit) {
    const text = update.state.doc.toString()
    const values = legacy ? {value_input: text} : {}
    if (legacy && !commit && !model._has_input) values._has_input = true
    if (commit) values.value = text
    const length = update.startState.doc.length
    if (length < largeDocument) return publish(values)
    const changes = []
    update.changes.iterChanges((from, to, _a, _b, insert) => changes.push({from, to, insert: insert.toString()}))
    publish(values, false)
    model.send_msg({action: "patch", revision: model._revision, length, changes, commit})
  }

  function commit() {
    if (!legacy || model.on_keyup || model.value === model.value_input) return
    const {doc} = editor.state
    const value = doc.toString()
    if (value === model.value || (model.value.includes("\r") && doc.eq(editor.state.toText(model.value)))) return
    if (doc.length < largeDocument) return publish({value})
    publish({value}, false)
    model.send_msg({action: "patch", revision: model._revision, length: doc.length, changes: [], commit: true})
  }

  function updated(update) {
    if (update.docChanged) {
      requests.cancel()
      // Before Panel #9333, a parent could disappear during an async child
      // build, leaving an unrendered view subscribed to this model.
      for (const other of view.model._event_views ?? []) {
        if (other.parent?.is_destroyed && !other.is_destroyed) other.remove()
      }
    }
    if (update.transactions.some(tr => tr.annotation(mirrored))) return
    if (update.docChanged && !receiving) syncText(update, !legacy || model.on_keyup || committing)
    if (update.selectionSet || update.docChanged) {
      if (legacy) publish({cursor: cursor(update.state)})
      else if (!receiving) {
        const changes = {selections: selections(update.state.selection)}
        if (update.docChanged && model.decorations.length) changes.decorations = readMarks(update.state)
        publish(changes)
      }
    }
    if (legacy && update.focusChanged && !update.view.hasFocus) commit()
  }

  function shortcuts() {
    const keys = []
    for (const action of ["run", "format"]) {
      for (const key of shortcutKeys(model[action + "_key"])) {
        keys.push({key, run: () => {
          if (model.disabled || model.readonly) return true
          suggestions.close(editor)
          commit()
          model.send_msg({action})
          return true
        }})
      }
    }
    if (!model.on_keyup) keys.push({key: "Mod-Enter", run: () => { commit(); return true }})
    return Prec.highest(keymap.of(keys))
  }

  function features(original = false) {
    const disabled = original || model.disabled || !!model.readonly
    const size = Math.max(1, model.indent)
    const accessible = model.keyboard_accessible
    const label = original ? "Original document" : model.label || model.filename || "Code editor"
    const base = [
      EditorState.readOnly.of(disabled), EditorView.editable.of(!disabled),
      EditorView.contentAttributes.of({"aria-label": label, "aria-readonly": String(disabled),
        tabindex: accessible ? "-1" : "0", "aria-multiline": "true"}),
      EditorState.tabSize.of(size), indentUnit.of(model.soft_tabs ? " ".repeat(size) : "\t"),
      EditorState.allowMultipleSelections.of(!legacy && model.multiple_selections),
      tooltips({parent: overlay}),
    ]
    if (legacy || model.line_numbers) base.push(lineNumbers())
    if (legacy || model.folding) base.push(foldGutter(), keymap.of(foldKeymap))
    if (legacy || model.bracket_matching) base.push(bracketMatching())
    if (legacy || model.highlight_active_line) base.push(highlightActiveLine(), highlightActiveLineGutter())
    if (legacy || model.search) base.push(keymap.of(searchKeymap))
    if (legacy ? model.soft_wrap : model.line_wrapping) base.push(EditorView.lineWrapping)
    if (original) return base
    if (!legacy && model.close_brackets) base.push(closeBrackets(), keymap.of(closeBracketsKeymap))
    if (model.placeholder) base.push(placeholder(model.placeholder))
    if (legacy) base.push(shortcuts(), suggestions.extension())
    else base.push(requests.extensions())
    if (!accessible && !disabled) base.push(keymap.of([{key: "Tab", run: indent, shift: indentLess}]))
    base.push(keymap.of([...defaultKeymap, ...historyKeymap]))
    return base
  }

  function colorOptions() {
    return theme(legacy ? model.theme : "panel", legacy ? (model.print_margin ? [80] : []) : model.rulers)
  }

  function configure() {
    notice.remove()
    requests.cancel()
    host.tabIndex = model.keyboard_accessible ? 0 : -1
    host.setAttribute("aria-label", model.label || model.filename || "Code editor")
    if (model.keyboard_accessible) host.setAttribute("aria-description", "Press Enter to edit.")
    else host.removeAttribute("aria-description")
    if (!legacy && !model.search) {
      closeSearchPanel(editor)
      if (merge) closeSearchPanel(merge.a)
    }
    editor.dispatch({effects: options.reconfigure(features())})
    merge?.a.dispatch({effects: options.reconfigure(features(true))})
  }

  function both(effect) {
    editor.dispatch({effects: effect})
    merge?.a.dispatch({effects: effect})
  }

  async function setLanguage() {
    const id = ++languageId
    const name = model.language
    const extension = await language(name, languages, load).catch(error => {
      console.error("Could not load CodeMirror language", name, error)
      return []
    })
    if (removed || id !== languageId) return
    both(syntax.reconfigure(extension))
    if (legacy && model.annotations.length) setAnnotations(editor, model.annotations)
  }

  async function setExtensions() {
    const id = ++moduleId
    const extensions = await Promise.all(model._modules.map(spec => modules.load(spec)))
    if (!removed && id === moduleId) editor.dispatch({effects: custom.reconfigure(extensions)})
  }

  async function setKeymap() {
    const id = ++keymapId
    const mode = model.keymap
    const extension = await bindings(mode, load).catch(error => {
      console.error("Could not load CodeMirror keymap", mode, error)
      return []
    })
    if (!removed && id === keymapId) editor.dispatch({effects: keyboard.reconfigure(extension)})
  }

  function setSelection() {
    const next = selection(editor.state.doc, model)
    if (!next.eq(editor.state.selection)) return editor.dispatch({selection: next, scrollIntoView: true})
    if (legacy) publish({cursor: cursor(editor.state)})
    else publish({selections: selections(editor.state.selection)})
  }

  function setText(text) {
    const {state} = editor
    const doc = state.toText(text)
    if (state.doc.eq(doc)) return
    const next = legacy ? EditorSelection.single(offset(doc, cursor(state))) : selection(doc, model)
    receiving = true
    try {
      editor.dispatch({changes: {from: 0, to: state.doc.length, insert: doc}, selection: next,
        effects: legacy ? [] : replaceMarks.of(model.decorations), annotations: Transaction.addToHistory.of(false)})
      if (!legacy) publish({selections: selections(editor.state.selection)})
      if (legacy && model.annotations.length) setAnnotations(editor, model.annotations)
    } finally { receiving = false }
  }

  function command(message) {
    if (removed) return
    const {command, start, end, text} = message
    const {doc} = editor.state
    if (command === "focus") {
      editor.focus()
      editor.dispatch({scrollIntoView: true})
    } else if (command === "scroll") {
      editor.dispatch({effects: EditorView.scrollIntoView(Math.min(doc.length, message.pos), {y: "center"})})
    } else if (command === "reply") requests.reply(message)
    else if (command === "complete") suggestions.reply(editor, message)
    else if (command === "resync") {
      // A replacement may already have arrived, followed by fresh local edits.
      if (message.base !== model._revision) return
      publish({...message.values, _revision: message.revision}, false)
      setText(buffer())
    }
    else if ((command === "changes" || command === "replace") && data.editor === editor) {
      const changes = message.changes ?? [{from: start ? offset(doc, start) : 0, to: end ? offset(doc, end) : doc.length, insert: text}]
      if (!validChanges(changes, doc.length)) return console.warn("Invalid change list for current document")
      const spec = {changes, annotations: isolateHistory.of("full")}
      if (command === "replace" && !start) spec.selection = {anchor: offset(editor.state.toText(text), cursor(editor.state))}
      // Record history in every view before publishing a single model update.
      for (const other of editors) {
        if (other !== editor) other.dispatch({...spec, annotations: [spec.annotations, mirrored.of(true)]})
      }
      committing = true
      try { editor.dispatch(spec) } finally { committing = false }
      commit()
    }
  }

  function keydown(event) {
    event.stopPropagation()
    const pane = editor.contentDOM.contains(event.target) ? editor : merge?.a.contentDOM.contains(event.target) ? merge.a : null
    if (event.target === host && event.key === "Enter") {
      event.preventDefault()
      editor.focus()
    } else if (event.key === "Tab" && model.keyboard_accessible && pane && !event.defaultPrevented) {
      // Move the browser's tab starting point out of the contenteditable.
      host.focus()
    } else if (event.key === "Escape") {
      suggestions.close(editor)
      if (model.keyboard_accessible && !event.defaultPrevented) host.focus()
    } else if (!event.defaultPrevented && pane?.state.readOnly && (event.key.length === 1 || ["Enter", "Backspace", "Delete"].includes(event.key)) && !event.ctrlKey && !event.metaKey) {
      const box = pane.dom.getBoundingClientRect()
      notice.style.left = `${box.left + 12}px`
      notice.style.top = `${box.top + 10}px`
      el.appendChild(notice)
      clearTimeout(timer)
      timer = setTimeout(() => notice.remove(), 2000)
    }
  }
  host.addEventListener("keydown", keydown)
  for (const name of ["keyup", "keypress"]) host.addEventListener(name, e => e.stopPropagation())
  function adjustScheme() {
    host.classList.toggle("cm-default-scheme", getComputedStyle(host).colorScheme === "normal")
    updateDark(editor)
    if (merge) updateDark(merge.a)
  }
  host.addEventListener("transitionend", adjustScheme)

  function destroy() {
    requests.cancel()
    suggestions.cancel()
    clearTimeout(timer)
    if (merge) merge.destroy()
    else editor?.destroy()
    merge = null
    editors.delete(editor)
    if (data.editor === editor) data.editor = view.model.editor = editors.values().next().value
  }

  function buffer() {
    return legacy && !model.on_keyup && model._has_input ? model.value_input : model.value
  }

  function mount() {
    destroy()
    const shared = [syntax.of([]), colors.of(colorOptions()), scheme.of([])]
    const extensions = [shared, history(), drawSelection(), keyboard.of([]), custom.of([]), options.of([]),
      EditorView.updateListener.of(updated)]
    if (legacy) extensions.push(aceMetrics, rows.of(markers(model.markers)), diagnostics.of(annotations(model.annotations)))
    else extensions.push(movingMarks)
    const config = {doc: legacy && editors.size ? data.editor.state.doc : buffer(), extensions}
    if (diff && model.mode === "side-by-side") {
      merge = new MergeView({parent: host, root, b: config, a: {doc: model.original, extensions: [shared, options.of([])]}})
      merge.dom.style.height = "100%"
      merge.dom.style.overflow = "auto"
      editor = merge.b
    } else {
      if (diff) extensions.push(unifiedMergeView({original: model.original, mergeControls: false}))
      editor = new EditorView({...config, parent: host, root})
    }
    if (legacy) editor.dom.classList.add("ace_editor")
    editors.add(editor)
    data.editor = view.model.editor = editor
    configure()
    setSelection()
    setLanguage()
    if (legacy) setAnnotations(editor, model.annotations)
    else {
      editor.dispatch({effects: replaceMarks.of(model.decorations)})
      setExtensions()
      setKeymap()
    }
    adjustScheme()
  }

  mount()
  model.on("filename", () => { if (model.filename) model.language = detect(model.filename, languages) })
  model.on("language", setLanguage)
  model.on("value", () => {
    if (writing) return
    if (legacy && model.value_input !== model.value) publish({value_input: model.value}, false)
    setText(model.value)
  })
  if (legacy) model.on("value_input", () => {
    if (!writing && !model.on_keyup && editors.size > 1) setText(model.value_input)
  })
  model.on(legacy ? "cursor" : "selections", () => { if (!writing) setSelection() })
  model.on(legacy ? ["theme", "print_margin"] : "rulers", () => {
    both(colors.reconfigure(colorOptions()))
    adjustScheme()
  })
  const watched = ["label", "filename", "disabled", "keyboard_accessible", "indent", "soft_tabs"]
  // Bokeh already defines disabled, so it cannot be a data alias.
  view.connect(view.model.properties.disabled.change, () => { model.disabled = view.model.disabled })
  model.on("disabled", () => { view.model.disabled = model.disabled })
  if (legacy) {
    watched.push("readonly", "soft_wrap", "run_key", "format_key", "on_keyup", "completions")
    model.on(["completions", "disabled", "readonly"], () => suggestions.close(editor))
    model.on("markers", () => editor.dispatch({effects: rows.reconfigure(markers(model.markers))}))
    model.on("annotations", () => {
      editor.dispatch({effects: diagnostics.reconfigure(annotations(model.annotations))})
      setAnnotations(editor, model.annotations)
    })
  } else {
    watched.push("line_numbers", "folding", "bracket_matching", "close_brackets", "highlight_active_line", "search",
      "multiple_selections", "line_wrapping", "placeholder", "debounce", "_providers")
    model.on("multiple_selections", setSelection)
    model.on("decorations", () => { if (!writing) editor.dispatch({effects: replaceMarks.of(model.decorations)}) })
    model.on("_modules", setExtensions)
    model.on("keymap", setKeymap)
    if (diff) model.on(["original", "mode"], mount)
  }
  model.on(watched, configure)
  model.on("msg:custom", command)
  model.on(["after_render", "resize"], () => { editor.requestMeasure(); merge?.a.requestMeasure(); adjustScheme() })
  model.on("remove", () => {
    removed = true
    observer.disconnect()
    overlay.remove()
    destroy()
  })
}
