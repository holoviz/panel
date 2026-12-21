import {UserEvent, event, server_event} from "@bokehjs/core/bokeh_events"
import type * as p from "@bokehjs/core/properties"
import {Signal} from "@bokehjs/core/signaling"
import {assert} from "@bokehjs/core/util/assert"
import {div} from "@bokehjs/core/dom"
import type {StyleSheetLike} from "@bokehjs/core/dom"
import {HTMLBox, HTMLBoxView} from "./layout"

import type {Ace} from "ace-code"
import type * as AceCode from "ace-code"
declare const ace: typeof AceCode

import {ID} from "./util"

import ace_css from "styles/models/ace.css"

const identifier = /[a-zA-Z_0-9$\u00A2-\u2000\u2070-\uFFFF]/
const word = new RegExp(`^${identifier.source}+$`)

type Position = [number, number]
type Completion = {value: string, meta?: string}
type Command =
  | {command: "focus"}
  | {command: "replace", text: string, start: Position | null, end: Position | null}
  | {command: "complete", request: string, items: Completion[]}

@server_event("ace_command")
class AceCommand extends UserEvent {
  declare readonly values: {data: Command}
}

@event("ace_event")
class AceEvent extends UserEvent {}

type Marker = {
  start_row: number
  end_row?: number
  start_column?: number
  end_column?: number
  class?: string | null
  gutter_class?: string | null
  type?: "fullLine" | "screenLine" | "text"
}

declare type ModeList = {
  getModeForPath(path: string): {mode: string}
}

export class AcePlotView extends HTMLBoxView {
  declare model: AcePlot

  protected _ace_editor: Ace.Editor | null = null
  protected _langTools: {keyWordCompleter: Ace.Completer}
  protected _default_completers: Ace.Completer[]
  protected _pending?: {request: string, prefix: string, callback: Ace.CompleterCallback}
  protected _editing = false
  protected _modelist: ModeList
  protected _container: HTMLDivElement
  protected _marker_ids: number[] = []
  protected _gutter_marks: [number, string][] = []

  protected get _editor(): Ace.Editor {
    assert(this._ace_editor != null, "the editor is only available once the view rendered")
    return this._ace_editor
  }

  override connect_signals(): void {
    super.connect_signals()

    const {code, theme, language, filename, print_margin, annotations, markers, soft_tabs, indent, readonly, keyboard_accessible, soft_wrap} = this.model.properties
    const {cursor, completions, run_key, format_key} = this.model.properties
    // A view that was built but never rendered has no editor to update.
    const rendered = <T extends unknown[]>(fn: (...args: T) => void) => (...args: T) => {
      if (this._ace_editor != null) {
        fn(...args)
      }
    }
    this.connect(this.model.command, rendered((data: Command) => this._command(data)))
    this.on_change(cursor, rendered(() => this._update_cursor()))
    this.on_change(completions, rendered(() => this._update_completions()))
    this.on_change([run_key, format_key, this.model.properties.on_keyup], rendered(() => this._update_shortcuts()))
    this.on_change(code, rendered(() => this._update_code_from_model()))
    this.on_change(theme, rendered(() => this._update_theme()))
    this.on_change(language, rendered(() => this._update_language()))
    this.on_change(filename, rendered(() => this._update_filename()))
    this.on_change(print_margin, rendered(() => this._update_print_margin()))
    this.on_change(annotations, rendered(() => this._add_annotations()))
    this.on_change(markers, rendered(() => this._update_markers()))
    this.on_change(indent, rendered(() => this._editor.setOptions({tabSize: this.model.indent})))
    this.on_change(soft_tabs, rendered(() => this._editor.setOptions({useSoftTabs: this.model.soft_tabs})))
    this.on_change(keyboard_accessible, rendered(() => this._editor.setOptions({enableKeyboardAccessibility: this.model.keyboard_accessible})))
    this.on_change(soft_wrap, rendered(() => this._editor.setOptions({wrap: this.model.soft_wrap})))
    this.on_change(readonly, rendered(() => this._update_readonly()))
  }

  override stylesheets(): StyleSheetLike[] {
    return [...super.stylesheets(), ace_css]
  }

  override remove(): void {
    this._ace_editor?.destroy()
    super.remove()
  }

  override render(): void {
    this._ace_editor?.destroy()
    super.render()

    this._container = div({
      id: ID(),
      style: {
        width: "100%",
        height: "100%",
        zIndex: "0",
      },
    })
    this.shadow_el.append(this._container)
    // ace.css transitions the background of the 'panel' theme, so that a
    // change of the color scheme or the CSS variables, e.g. once a theme
    // stylesheet loads, ends in a transition.
    this._container.addEventListener("transitionend", (event) => {
      if (event.target === this._container) {
        this._update_dark()
      }
    })
    this._container.textContent = this.model.code
    this._ace_editor = ace.edit(this._container)
    this._editor.renderer.attachToShadowRoot()
    this._langTools = (ace as any).require("ace/ext/language_tools")
    this._modelist = (ace as any).require("ace/ext/modelist")
    this._editor.setOptions({
      enableBasicAutocompletion: true,
      tabSize: this.model.indent,
      useSoftTabs: this.model.soft_tabs,
      enableKeyboardAccessibility: this.model.keyboard_accessible,
      wrap: this.model.soft_wrap,
      enableSnippets: true,
      fontFamily: "monospace", //hack for cursor position
    })
    this._default_completers = this._editor.completers
    this._update_completions()
    this._update_theme()
    this._update_filename()
    this._update_language()
    this._update_readonly()
    this._marker_ids = []
    this._gutter_marks = []
    this._update_markers()
    this._editor.setShowPrintMargin(this.model.print_margin)
    this._update_cursor()
    this._editor.selection.on("changeCursor", () => this._sync_cursor())
    this._editor.on("change", () => {
      if (!this._editing) {
        this._sync_code(this.model.on_keyup)
      }
    })
    this._editor.on("blur", () => {
      if (!this.model.on_keyup) {
        this._sync_code(true)
      }
    })
    this._update_shortcuts()
  }

  _update_shortcuts(): void {
    const {commands} = this._editor
    commands.removeCommand("updateCodeFromEditor")
    if (!this.model.on_keyup) {
      commands.addCommand({
        name: "updateCodeFromEditor",
        bindKey: {win: "Ctrl-Enter", mac: "Command-Enter"},
        exec: () => this._sync_code(true),
      })
    }
    for (const action of ["run", "format"] as const) {
      const name = `panel-${action}`
      const bindKey = this.model[`${action}_key`]
      commands.removeCommand(name)
      if (bindKey != null && bindKey !== "") {
        commands.addCommand({
          name, bindKey,
          exec: () => {
            this._editor.completer?.detach()
            this._sync_code(true)
            this.model.trigger_event(new AceEvent({data: {action}}))
          },
        })
      }
    }
  }

  protected readonly _sync_completion: Ace.execEventHandler = ({command, editor}) => {
    const completer = editor.completer
    // An open popup keeps filtering from its original start, even across operators.
    if (command.name === "insertstring" && !identifier.test(editor.session.getPrecedingCharacter())) {
      completer?.detach()
    } else if (completer?.activated === true && command.readOnly === true && !this._in_word(completer.base)) {
      // Moving or selecting past the word must not restart completion on another one.
      completer.detach()
    } else if (completer?.activated === true && completer.changeTimer.isPending()) {
      // Ace refilters the popup on a timer, which queued key events run
      // before, so Enter could insert the match over a stale prefix.
      completer.changeTimer.cancel()
      if (completer.completions == null) {
        // Before the first results arrive the timer would gather again on a
        // new anchor and never show the popup. The pending request shows it
        // and asks again if the prefix has moved on.
        return
      }
      const {completions} = completer
      const pending = this._pending != null
      completer.updateCompletions(true)
      // When the keywords run out Python may still match, but a sole exact
      // match also closes the popup and must stay closed so Enter starts a
      // new line and an accepted match is not reopened.
      if (pending && completions.filtered.length === 0) {
        this._restart_completion()
      }
    }
  }

  // Ace only handles Escape once the popup is open, so a completion still
  // waiting for Python would open after it.
  protected readonly _escape_completion = {
    handleKeyboard: (_data: unknown, hashId: number, keyString: string) => {
      const {completer} = this._editor
      if (hashId === 0 && keyString === "esc" && completer?.activated === true) {
        completer.detach()
      }
    },
  }

  _update_completions(): void {
    const {completions} = this.model
    this._editor.commands.off("afterExec", this._sync_completion)
    this._editor.keyBinding.removeKeyboardHandler(this._escape_completion)
    this._editor.completer?.detach()
    this._pending = undefined
    this._editor.setOptions({enableLiveAutocompletion: completions != null})
    if (completions == null) {
      this._editor.completers = this._default_completers
      return
    }
    this._editor.commands.on("afterExec", this._sync_completion)
    this._editor.keyBinding.addKeyboardHandler(this._escape_completion)
    const words: Ace.Completer = {
      identifierRegexps: [identifier],
      getCompletions: (_editor, _session, _position, prefix, callback) => {
        if (Array.isArray(completions)) {
          callback(null, completions.map((item) => ({...item, score: 1000})))
        } else {
          this._request_completions(prefix, callback)
        }
      },
      cancel: () => { this._pending = undefined },
    }
    this._editor.completers = [words, this._langTools.keyWordCompleter]
  }

  _request_completions(prefix: string, callback: Ace.CompleterCallback): void {
    const request = ID()
    this._pending = {request, prefix, callback}
    this.model.trigger_event(new AceEvent({data: {action: "complete", prefix, request}}))
  }

  _in_word(base: Ace.Point): boolean {
    const editor = this._editor
    const current = editor.session.getTextRange({start: base, end: editor.getCursorPosition()})
    return current === "" || word.test(current)
  }

  _restart_completion(): void {
    const editor = this._editor
    const completer = editor.completer!
    if (identifier.test(editor.session.getPrecedingCharacter()) && "showPopup" in completer) {
      completer.showPopup(editor)
    } else {
      completer.detach()
    }
  }

  _command(data: Command): void {
    const editor = this._editor
    if (data.command === "focus") {
      editor.focus()
      editor.renderer.scrollCursorIntoView()
    } else if (data.command === "complete") {
      if (this._pending?.request !== data.request) {
        return
      }
      const {prefix, callback} = this._pending
      this._pending = undefined
      const {base} = editor.completer!
      const current = editor.session.getTextRange({start: base, end: editor.getCursorPosition()})
      if (current === prefix) {
        callback(null, data.items.map((item) => ({...item, score: 1000})))
      } else if (word.test(current)) {
        this._request_completions(current, callback)
      } else {
        // Indenting or pasting moved the cursor past the anchored word.
        this._restart_completion()
      }
    } else {
      this._replace(data.text, data.start, data.end)
    }
  }

  _replace(text: string, start: Position | null, end: Position | null): void {
    const {session} = this._editor
    const last = session.getLength() - 1
    const [row, column] = start ?? [0, 0]
    const [end_row, end_column] = end ?? [last, session.getLine(last).length]
    const range = new ace.Range(row, column, end_row, end_column)
    this._edit(() => {
      session.markUndoGroup()
      session.replace(range, text)
      session.markUndoGroup()
    }, start == null)
    this._sync_code(true)
  }

  _edit(edit: () => void, preserve_cursor: boolean): void {
    const cursor = this._editor.getCursorPosition()
    // Ace emits separate changes for removal and insertion.
    this._editing = true
    try {
      edit()
      this._editor.clearSelection()
      if (preserve_cursor) {
        this._editor.moveCursorToPosition(cursor)
      }
    } finally {
      this._editing = false
    }
    this._sync_cursor()
  }

  _sync_cursor(): void {
    if (!this._editing) {
      const {row, column} = this._editor.getCursorPosition()
      this.model.cursor = [row, column]
    }
  }

  _update_cursor(): void {
    const [row, column] = this.model.cursor
    const pos = this._editor.getCursorPosition()
    if (row !== pos.row || column !== pos.column) {
      this._editor.gotoLine(row + 1, column, false)
      this._sync_cursor()
    }
  }

  _update_code_from_model(): void {
    if (this._editor.getValue() != this.model.code) {
      const scrollTop = this._editor.session.getScrollTop()
      const scrollLeft = this._editor.session.getScrollLeft()
      this._edit(() => this._editor.setValue(this.model.code, -1), true)
      this._editor.session.setScrollTop(scrollTop)
      this._editor.session.setScrollLeft(scrollLeft)
    }
  }

  _update_readonly(): void {
    this._editor.setReadOnly(this.model.readonly)
    // Ace creates the "Editing is disabled" tooltip on document.body, outside
    // the shadow root holding Ace's CSS, unless the editor already has one.
    // It drops the tooltip whenever read-only is turned off, so attach a new
    // one to the shadow root each time it is turned on.
    const editor = this._editor as any
    if (this.model.readonly && editor.hoverTooltip == null) {
      const {HoverTooltip} = (ace as any).require("ace/tooltip")
      editor.hoverTooltip = new HoverTooltip(this.shadow_el)
    }
  }

  _update_markers(): void {
    const session = this._editor.session
    for (const id of this._marker_ids) {
      session.removeMarker(id)
    }
    for (const [row, cls] of this._gutter_marks) {
      session.removeGutterDecoration(row, cls)
    }
    this._marker_ids = []
    this._gutter_marks = []
    const {Range} = (ace as any).require("ace/range")
    for (const marker of this.model.markers as Marker[]) {
      const start = marker.start_row
      if (typeof start !== "number") {
        continue
      }
      const end = marker.end_row ?? start
      const cls = marker.class === undefined ? "pn-ace-marker" : marker.class
      if (cls != null && cls !== "") {
        const type = marker.type ?? "fullLine"
        const range = type === "text"
          ? new Range(start, marker.start_column ?? 0, end, marker.end_column ?? Infinity)
          : new Range(start, 0, end, Infinity)
        this._marker_ids.push(session.addMarker(range, cls, type, false))
      }
      if (marker.gutter_class != null && marker.gutter_class !== "") {
        for (let row = start; row <= end; row++) {
          session.addGutterDecoration(row, marker.gutter_class)
          this._gutter_marks.push([row, marker.gutter_class])
        }
      }
    }
  }

  _update_print_margin(): void {
    this._editor.setShowPrintMargin(this.model.print_margin)
  }

  _sync_code(commit: boolean): void {
    const code = this._editor.getValue()
    // Python copies value into value_input, so send code_input first.
    this.model.code_input = code
    if (commit) {
      this.model.code = code
    }
  }

  _update_theme(): void {
    if (this.model.theme === "panel") {
      // ace.css, installed in the shadow root, styles the theme, so there
      // is no CSS for Ace to inject.
      const theme: Ace.Theme = {cssClass: "ace-panel", cssText: "", isDark: false}
      this._editor.setTheme(theme, () => this._update_dark())
    } else {
      this._editor.setTheme(`ace/theme/${this.model.theme}`)
    }
  }

  _update_dark(): void {
    // Whether the 'panel' theme is dark depends on the CSS variables and the
    // color scheme, so Ace's dark styles follow the computed background.
    const renderer = this._editor.renderer as any
    if (renderer.theme?.cssClass !== "ace-panel") {
      return
    }
    const bg = getComputedStyle(this._editor.container).backgroundColor
    const channels = (bg.match(/[\d.]+/g) ?? []).map(Number)
    if (!bg.startsWith("rgb") || channels.length < 3 || channels[3] === 0) {
      return
    }
    const [r, g, b] = channels
    const dark = (0.299*r + 0.587*g + 0.114*b) / 255 < 0.5
    renderer.theme.isDark = dark
    this._editor.container.classList.toggle("ace_dark", dark)
  }

  _update_filename(): void {
    if (this.model.filename) {
      const mode = this._modelist.getModeForPath(this.model.filename).mode
      this.model.language = mode.slice(9)
    }
  }

  _update_language(): void {
    if (this.model.language != null) {
      this._editor.session.setMode(`ace/mode/${this.model.language}`)
      // Re-apply annotations after mode change, since setMode may
      // spawn a new worker that would overwrite user annotations.
      this._add_annotations()
    }
  }

  _add_annotations(): void {
    // Toggle the Ace worker BEFORE setting annotations, because
    // disabling the worker clears the session's annotations.
    this._editor.session.setUseWorker(this.model.annotations.length === 0)
    this._editor.session.setAnnotations(this.model.annotations)
  }

  override after_layout(): void {
    super.after_layout()
    if (this._ace_editor != null) {
      this._ace_editor.resize()
      this._update_dark()
    }
  }
}

export namespace AcePlot {
  export type Attrs = p.AttrsOf<Props>
  export type Props = HTMLBox.Props & {
    code: p.Property<string>
    code_input: p.Property<string>
    completions: p.Property<Completion[] | "python" | null>
    cursor: p.Property<Position>
    format_key: p.Property<string | null>
    run_key: p.Property<string | null>
    on_keyup: p.Property<boolean>
    language: p.Property<string>
    markers: p.Property<any[]>
    filename: p.Property<string | null>
    indent: p.Property<number>
    keyboard_accessible: p.Property<boolean>
    theme: p.Property<string>
    annotations: p.Property<any[]>
    print_margin: p.Property<boolean>
    readonly: p.Property<boolean>
    soft_tabs: p.Property<boolean>
    soft_wrap: p.Property<boolean>
  }
}

export interface AcePlot extends AcePlot.Attrs {}

export class AcePlot extends HTMLBox {
  declare properties: AcePlot.Props

  readonly command = new Signal<Command, this>(this, "command")

  override initialize(): void {
    super.initialize()
    this.on_event(AceCommand, (event) => this.command.emit(event.values.data))
  }

  static override __module__ = "panel.models.ace"

  static {
    this.prototype.default_view = AcePlotView

    this.define<AcePlot.Props>(({Any, Bool, Enum, Int, List, Str, Nullable, Or, Tuple}) => ({
      annotations:  [ List(Any),      []  ],
      code:         [ Str,            ""  ],
      code_input:   [ Str,            ""  ],
      completions:  [ Nullable(Or(Enum("python"), List(Any))), null ],
      cursor:       [ Tuple(Int, Int), [0, 0] ],
      format_key:   [ Nullable(Str), null ],
      run_key:      [ Nullable(Str), null ],
      filename:     [ Nullable(Str), null ],
      indent:       [ Int,              4 ],
      keyboard_accessible: [ Bool,         false ],
      language:     [ Str,             "" ],
      markers:      [ List(Any),      []  ],
      on_keyup:     [ Bool,          true ],
      print_margin: [ Bool,         false ],
      theme:        [ Str, "github_light_default" ],
      readonly:     [ Bool,         false ],
      soft_tabs:    [ Bool,         false ],
      soft_wrap:    [ Bool,         false ],
    }))

    this.override<AcePlot.Props>({
      height: 300,
      width: 300,
    })
  }
}
