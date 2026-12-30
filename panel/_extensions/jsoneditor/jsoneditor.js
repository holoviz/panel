import JSONEditor from "jsoneditor/dist/panel.js"
import Picker from "vanilla-picker/dist/vanilla-picker.csp.mjs"

const cleanup = new WeakMap()

function update(editor, value) {
  const root = editor.container.getRootNode()
  const active = root.activeElement
  if (active && active === editor.textarea) {
    const {selectionStart, selectionEnd, selectionDirection} = active
    editor.update(value)
    active.setSelectionRange(selectionStart, selectionEnd, selectionDirection)
  } else if (active?.isContentEditable && editor.frame.contains(active)) {
    const selection = root.getSelection?.() ?? window.getSelection()
    if (!selection) return editor.update(value)
    const {anchorOffset, focusOffset} = selection
    editor.update(value)
    if (active.isConnected && active.firstChild?.nodeType === Node.TEXT_NODE) {
      const text = active.firstChild
      selection.setBaseAndExtent(text, Math.min(anchorOffset, text.length), text, Math.min(focusOffset, text.length))
    }
  } else editor.update(value)
}

export function render({model, el, view}) {
  cleanup.get(view)?.()
  // The library reserves .jsoneditor for its own frame.
  el.classList.replace("jsoneditor", "jsoneditor-container")
  let draft, picker
  let editing = false
  let removed = false
  const mode = () => model.disabled ? "view" : model.mode
  const editor = new JSONEditor(el, {
    mode: mode(), modalAnchor: el, popupAnchor: el, templates: model.templates,
    onColorPicker(parent, color, onChange) {
      picker?.closeHandler()
      const top = parent.getBoundingClientRect().top
      picker = new Picker({
        parent, color, popup: top > 300 && window.innerHeight - top < 300 ? "top" : "bottom",
        onDone: color => onChange(color.rgba[3] === 1 ? color.hex.slice(0, 7) : color.hex),
        onClose() {
          picker.destroy()
          picker = null
          parent.destroy()
        },
      })
      picker.show()
      parent.querySelector("input").focus()
    },
    onSelectionChange(start, end) {
      if (!removed) model.selection = start ? [start, end] : []
    },
    onChangeText(text) {
      if (removed) return
      let value
      try {
        value = JSON.parse(text)
      } catch {
        draft = text
        return
      }
      draft = undefined
      editing = true
      try {
        model.value = value
      } finally {
        editing = false
      }
      model.send_event("json_edit", new CustomEvent("json_edit", {detail: value}))
      // Direct Bokeh listeners expect the JSON itself, not a serialized DOM event.
      const callbacks = view.model.js_event_callbacks
      const listeners = callbacks.get?.("json_edit") ?? callbacks.json_edit
      if (view.model.subscribed_events.has("json_edit") || listeners?.length) {
        const {ModelEvent} = window.Bokeh.require("core/bokeh_events")
        class JSONEditEvent extends ModelEvent {
          event_name = "json_edit"
          data = value
          get event_values() { return {model: this.origin, data: this.data} }
        }
        view.model.trigger_event(new JSONEditEvent())
      }
    },
  })
  editor.set(model.value)

  function controls() {
    // Recreating these controls would discard expansion, focus and undo history.
    editor.menu.style.display = model.menu ? "" : "none"
    el.querySelector(".jsoneditor-outer").classList.toggle("has-main-menu-bar", model.menu)
    if (editor.searchBox) editor.searchBox.dom.wrapper.style.display = model.search ? "" : "none"
  }

  async function validate() {
    const schema = model.schema
    if (!schema || !Object.keys(schema).length) {
      if (editor.options.schema) editor.setSchema(null)
      return
    }
    try {
      const url = model.esm.files?.["jsoneditor-ajv.js"] ?? new URL("./jsoneditor-ajv.js", import.meta.url).href
      const {validator} = await import(url)
      if (removed || schema !== model.schema) return
      editor.options.ajv = validator()
      editor.setSchema(schema)
    } catch (error) {
      if (removed || schema !== model.schema) return
      editor.setSchema(null)
      console.warn("JSONEditor: schema validation unavailable", error)
    }
  }

  function dismiss() {
    el.querySelector(".jsoneditor-modal .pico-close")?.click()
    picker?.closeHandler()
    for (const anchor of el.querySelectorAll(".jsoneditor-anchor")) anchor.destroy()
  }
  function changeMode() {
    const next = mode()
    if (editor.getMode() === next) return
    dismiss()
    // setMode parses the current text, which may be an unfinished edit.
    if (draft != null && editor.getMode() === "text") editor.set(model.value)
    editor.setMode(next)
    if (draft != null && next === "text") editor.setText(draft)
    if (model.selection.length) model.selection = []
    controls()
  }
  function keydown(event) {
    if (event.target.matches(".jsoneditor-color:not(.jsoneditor-color-readonly)") && ["Enter", " "].includes(event.key)) {
      event.preventDefault()
      event.target.click()
    }
  }
  function dispose() {
    el.removeEventListener("keydown", keydown)
    removed = true
    dismiss()
    editor.destroy()
    cleanup.delete(view)
  }
  el.addEventListener("keydown", keydown)
  controls()
  validate()
  model.on("value", () => {
    if (editing) return
    draft = undefined
    update(editor, model.value)
  })
  model.on(["menu", "search"], controls)
  model.on(["mode", "disabled"], changeMode)
  model.on("templates", () => { editor.options.templates = model.templates })
  model.on("schema", validate)
  model.on("remove", dispose)
  cleanup.set(view, dispose)
}
