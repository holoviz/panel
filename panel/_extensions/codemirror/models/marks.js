import {RangeSet, StateEffect, StateField} from "@codemirror/state"
import {Decoration, EditorView, GutterMarker, lineNumberMarkers} from "@codemirror/view"
import {syntaxTree} from "@codemirror/language"
import {forEachDiagnostic, lintGutter, linter, setDiagnostics} from "@codemirror/lint"

export function offset(doc, [row, column]) {
  if (!Number.isInteger(row)) row = 0
  if (!Number.isInteger(column) && column !== Infinity) column = 0
  if (row >= doc.lines) return doc.length
  const line = doc.line(Math.max(0, row) + 1)
  return Math.min(line.from + Math.max(0, column), line.to)
}

export function cursor(state) {
  const pos = state.selection.main.head
  const line = state.doc.lineAt(pos)
  return [line.number - 1, pos - line.from]
}

class GutterClass extends GutterMarker {
  constructor(cls) {
    super()
    this.elementClass = cls
  }
  eq(other) { return this.elementClass === other.elementClass }
}

// Compatibility markers are anchored to row numbers, not to the underlying text.
export function markers(items) {
  if (!items.length) return []
  return [EditorView.decorations.compute(["doc"], ({doc}) => {
    const marks = []
    for (const item of items) {
      const {start_row: start, end_row: end = start, class: cls = "pn-ace-marker"} = item
      if (!cls || start >= doc.lines) continue
      const style = {class: `cm-legacyMarker ${cls}`}
      if (item.type === "text") {
        const from = offset(doc, [start, item.start_column ?? 0])
        const to = offset(doc, [end, item.end_column ?? Infinity])
        if (from < to) marks.push(Decoration.mark(style).range(from, to))
      } else {
        for (let row = start; row <= end && row < doc.lines; row++) {
          marks.push(Decoration.line(style).range(doc.line(row + 1).from))
        }
      }
    }
    return Decoration.set(marks, true)
  }), lineNumberMarkers.compute(["doc"], ({doc}) => {
    const rows = []
    for (const {start_row, end_row = start_row, gutter_class} of items) {
      if (!gutter_class) continue
      const marker = new GutterClass(gutter_class)
      for (let row = start_row; row <= end_row && row < doc.lines; row++) {
        rows.push(marker.range(doc.line(row + 1).from))
      }
    }
    return RangeSet.of(rows, true)
  })]
}

function decorate(doc, items) {
  const marks = []
  for (const {from, to, class: cls} of items) {
    if (from > doc.length) continue
    if (to == null) marks.push(Decoration.line({class: cls}).range(doc.lineAt(from).from))
    else if (from < doc.length) marks.push(Decoration.mark({class: cls}).range(from, Math.min(to, doc.length)))
  }
  return Decoration.set(marks, true)
}

export const replaceMarks = StateEffect.define()
export const movingMarks = StateField.define({
  create: () => Decoration.none,
  update(marks, tr) {
    for (const effect of tr.effects) {
      if (effect.is(replaceMarks)) return decorate(tr.newDoc, effect.value)
    }
    return marks.map(tr.changes)
  },
  provide: field => EditorView.decorations.from(field),
})

export function readMarks(state) {
  const result = []
  for (let mark = state.field(movingMarks).iter(); mark.value; mark.next()) {
    const item = {from: mark.from, class: mark.value.spec.class}
    if (mark.from !== mark.to) item.to = mark.to
    result.push(item)
  }
  return result
}

function syntaxErrors(view) {
  const errors = []
  // The parser runs incrementally. Don't force a full parse of a large buffer.
  syntaxTree(view.state).iterate({enter({type, from, to}) {
    if (type.isError) errors.push({from, to, severity: "error", message: "Syntax error"})
    return errors.length < 100
  }})
  return errors
}

export function annotations(items) {
  return [lintGutter(), items.length ? [] : linter(syntaxErrors, {
    delay: 150,
    needsRefresh: update => syntaxTree(update.startState) !== syntaxTree(update.state),
  })]
}

export function diagnostic(from, to, severity, message, actions) {
  if (!["error", "warning", "info", "hint"].includes(severity)) severity = "info"
  if (message != null && typeof message === "object") message = JSON.stringify(message)
  return {from, to, severity, message: String(message ?? ""), actions}
}

export function setAnnotations(view, items) {
  const doc = view.state.doc
  view.dispatch(setDiagnostics(view.state, items.map(item => {
    const from = offset(doc, [item.row ?? 0, item.column ?? 0])
    return diagnostic(from, Math.min(doc.length, from + 1), item.type, item.text)
  })))
}

export function diagnostics(state) {
  const result = []
  forEachDiagnostic(state, d => result.push(d))
  return result
}
