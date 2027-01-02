import {display, undisplay} from "@bokehjs/core/dom"
import {sum} from "@bokehjs/core/util/arrayable"
import {delay, paint} from "@bokehjs/core/util/defer"
import {isArray, isBoolean, isFunction, isString, isNumber} from "@bokehjs/core/util/types"
import {ModelEvent} from "@bokehjs/core/bokeh_events"
import type {StyleSheetLike} from "@bokehjs/core/dom"
import {div} from "@bokehjs/core/dom"
import {Enum} from "@bokehjs/core/kinds"
import type * as p from "@bokehjs/core/properties"
import {Model} from "@bokehjs/model"
import type {LayoutDOM} from "@bokehjs/models/layouts/layout_dom"
import {ColumnDataSource} from "@bokehjs/models/sources/column_data_source"
import type {Attrs, Data} from "@bokehjs/core/types"
import {ColumnsStreamedEvent} from "@bokehjs/document/events"
import type {DocumentChangedEvent} from "@bokehjs/document/events"

import {debounce} from "debounce"

import {cell_formatter} from "./cell_formatters"
import {comm_settings} from "./comm_manager"
import {transform_cds_rows_to_records, transform_cds_to_records} from "./data"
import {HTMLBox, HTMLBoxView} from "./layout"
import {schedule_when, transformJsPlaceholders} from "./util"

import tabulator_css from "styles/models/tabulator.css"

export class TableEditEvent extends ModelEvent {
  constructor(readonly column: string, readonly row: number, readonly value?: unknown, readonly old?: unknown) {
    super()
  }

  protected override get event_values(): Attrs {
    return {model: this.origin, column: this.column, row: this.row, value: this.value, old: this.old}
  }

  static {
    this.prototype.event_name = "table-edit"
  }
}

export class CellClickEvent extends ModelEvent {
  constructor(readonly column: string, readonly row: number) {
    super()
  }

  protected override get event_values(): Attrs {
    return {model: this.origin, column: this.column, row: this.row}
  }

  static {
    this.prototype.event_name = "cell-click"
  }
}

export class SelectionEvent extends ModelEvent {
  constructor(readonly indices: number[], readonly selected: boolean, readonly flush: boolean = false) {
    super()
  }

  protected override get event_values(): Attrs {
    return {model: this.origin, indices: this.indices, selected: this.selected, flush: this.flush}
  }

  static {
    this.prototype.event_name = "selection-change"
  }
}

declare const Tabulator: any

function find_group(key: any, value: string, records: any[]): any {
  for (const record of records) {
    if (record[key] == value) {
      return record
    }
  }
  return null
}

function summarize(grouped: any[], columns: any[], aggregators: any[], depth: number = 0): any {
  const summary: any = {}
  if (grouped.length == 0) {
    return summary
  }
  // depth level 0 is the root, finish here
  let aggs = ""
  if (depth > 0) {
    aggs = aggregators[depth-1]
  }

  for (const group of grouped) {
    const subsummary = summarize(group._children, columns, aggregators, depth+1)
    for (const col in subsummary) {
      if (isArray(subsummary[col])) {
        group[col] = sum(subsummary[col] as number[]) / subsummary[col].length
      } else {
        group[col] = subsummary[col]
      }
    }

    for (const column of columns.slice(1)) {
      // if no aggregation method provided for an index level,
      // or a specific column of an index level, do not aggregate data
      let agg: string = ""
      if (typeof aggs === "string") {
        agg = aggs
      } else if (column.field in aggs) {
        agg = aggs[column.field]
      }
      const val = group[column.field]
      if (column.field in summary) {
        const old_val = summary[column.field]
        if (agg === "min") {
          summary[column.field] = (val < old_val) ? val : old_val
        } else if (agg === "max") {
          summary[column.field] = (val > old_val) ? val : old_val
        } else if (agg === "sum") {
          summary[column.field] = val + old_val
        } else if (agg === "mean") {
          if (isArray(summary[column.field])) {
            summary[column.field].push(val)
          } else {
            summary[column.field] = [old_val, val]
          }
        }
      } else if (agg) {
        summary[column.field] = val
      }
    }
  }
  return summary
}

function group_data(records: any[], columns: any[], indexes: string[], aggregators: any): any[] {
  const grouped = []
  const index_field = columns[0].field
  for (const record of records) {
    const value = record[indexes[0]]
    let group = find_group(index_field, value, grouped)
    if (group == null) {
      group = {_children: []}
      group[index_field] = value
      grouped.push(group)
    }
    let subgroup = group
    for (const index of indexes.slice(1)) {
      subgroup = find_group(index_field, record[index], subgroup._children)
      if (subgroup == null) {
        subgroup = {_children: []}
        subgroup[index_field] = record[index]
        group._children.push(subgroup)
      }
      for (const column of columns.slice(1)) {
        subgroup[column.field] = record[column]
      }
      group = subgroup
    }
    for (const column of columns.slice(1)) {
      subgroup[column.field] = record[column.field]
    }
    // Leaf rows keep the row index so cell styles can be looked up
    subgroup._index = record._index
  }
  const aggs = []
  for (const index of indexes) {
    if (index in aggregators) {
      if (aggregators[index] instanceof Map) {
        // when some column names are numeric, need to convert that from a Map to an Object
        aggs.push(Object.fromEntries(aggregators[index]))
      } else {
        aggs.push(aggregators[index])
      }
    } else {
      aggs.push("")
    }
  }
  summarize(grouped, columns, aggs)
  return grouped
}

const timestampSorter = function(a: any, b: any, _aRow: any, _bRow: any, _column: any, _dir: any, _params: any) {
  // Bokeh/Panel serializes datetime objects as UNIX timestamps (in milliseconds).

  //a, b - the two values being compared
  //aRow, bRow - the row components for the values being compared (useful if you need to access additional fields in the row data for the sort)
  //column - the column component for the column being sorted
  //dir - the direction of the sort ("asc" or "desc")
  //sorterParams - sorterParams object from column definition array

  // Added an _ in front of some parameters as they're unused and the Typescript compiler was complaining about it.

  // const alignEmptyValues = params.alignEmptyValues
  let emptyAlign: any
  emptyAlign = 0

  const opts = {zone: new (window as any).luxon.IANAZone("UTC")}

  if (Number.isNaN(a)) {
    a = (window as any).luxon.DateTime.fromISO("invalid")
  } else {
    a = (window as any).luxon.DateTime.fromMillis(a, opts)
  }
  if (Number.isNaN(b)) {
    b = (window as any).luxon.DateTime.fromISO("invalid")
  } else {
    b = (window as any).luxon.DateTime.fromMillis(b, opts)
  }

  if (!a.isValid) {
    emptyAlign = !b.isValid ? 0 : -1
  } else if (!b.isValid) {
    emptyAlign =  1
  } else {
    //compare valid values
    return a - b
  }

  // Invalid (e.g. NaN) always at the bottom
  emptyAlign *= -1

  return emptyAlign
}

const dateEditor = function(cell: any, onRendered: any, success: any, cancel: any) {
  //cell - the cell component for the editable cell
  //onRendered - function to call when the editor has been rendered
  //success - function to call to pass the successfully updated value to Tabulator
  //cancel - function to call to abort the edit and return to a normal cell

  //create and style input
  const rawValue = cell.getValue()
  const opts = {zone: new (window as any).luxon.IANAZone("UTC")}
  let cellValue: any
  if (rawValue === "NaN" || rawValue === null) {
    cellValue = null
  } else {
    cellValue = (window as any).luxon.DateTime.fromMillis(rawValue, opts).toFormat("yyyy-MM-dd")
  }
  const input = document.createElement("input")

  input.setAttribute("type", "date")

  input.style.padding = "4px"
  input.style.width = "100%"
  input.style.boxSizing = "border-box"

  input.value = cellValue

  onRendered(() => {
    input.focus()
    input.style.height = "100%"
  })

  function onChange() {
    const new_val = (window as any).luxon.DateTime.fromFormat(input.value, "yyyy-MM-dd", opts).toMillis()
    if (new_val != cellValue) {
      success(new_val)
    } else {
      cancel()
    }
  }

  //submit new value on blur or change
  input.addEventListener("blur", onChange)

  //submit new value on enter
  input.addEventListener("keydown", (e) => {
    if (e.key == "Enter") {
      setTimeout(onChange, 100)
    }

    if (e.key == "Escape") {
      setTimeout(cancel, 100)
    }
  })

  return input
}

const TICK_CROSS_DEFAULT_TICKS = [
  '<svg enable-background="new 0 0 24 24" height="14" width="14" viewBox="0 0 24 24" xml:space="preserve" ><path fill="#2DC214" clip-rule="evenodd" d="M21.652,3.211c-0.293-0.295-0.77-0.295-1.061,0L9.41,14.34  c-0.293,0.297-0.771,0.297-1.062,0L3.449,9.351C3.304,9.203,3.114,9.13,2.923,9.129C2.73,9.128,2.534,9.201,2.387,9.351  l-2.165,1.946C0.078,11.445,0,11.63,0,11.823c0,0.194,0.078,0.397,0.223,0.544l4.94,5.184c0.292,0.296,0.771,0.776,1.062,1.07  l2.124,2.141c0.292,0.293,0.769,0.293,1.062,0l14.366-14.34c0.293-0.294,0.293-0.777,0-1.071L21.652,3.211z" fill-rule="evenodd"/></svg>',
  '<svg enable-background="new 0 0 24 24" height="14" width="14" viewBox="0 0 24 24" xml:space="preserve" ><path class="tabulator-tick" clip-rule="evenodd" d="M21.652,3.211c-0.293-0.295-0.77-0.295-1.061,0L9.41,14.34  c-0.293,0.297-0.771,0.297-1.062,0L3.449,9.351C3.304,9.203,3.114,9.13,2.923,9.129C2.73,9.128,2.534,9.201,2.387,9.351  l-2.165,1.946C0.078,11.445,0,11.63,0,11.823c0,0.194,0.078,0.397,0.223,0.544l4.94,5.184c0.292,0.296,0.771,0.776,1.062,1.07  l2.124,2.141c0.292,0.293,0.769,0.293,1.062,0l14.366-14.34c0.293-0.294,0.293-0.777,0-1.071L21.652,3.211z" fill-rule="evenodd"/></svg>',
]
const TICK_CROSS_DEFAULT_CROSSES = [
  '<svg enable-background="new 0 0 24 24" height="14" width="14"  viewBox="0 0 24 24" xml:space="preserve" ><path fill="#CE1515" d="M22.245,4.015c0.313,0.313,0.313,0.826,0,1.139l-6.276,6.27c-0.313,0.312-0.313,0.826,0,1.14l6.273,6.272  c0.313,0.313,0.313,0.826,0,1.14l-2.285,2.277c-0.314,0.312-0.828,0.312-1.142,0l-6.271-6.271c-0.313-0.313-0.828-0.313-1.141,0  l-6.276,6.267c-0.313,0.313-0.828,0.313-1.141,0l-2.282-2.28c-0.313-0.313-0.313-0.826,0-1.14l6.278-6.269  c0.313-0.312,0.313-0.826,0-1.14L1.709,5.147c-0.314-0.313-0.314-0.827,0-1.14l2.284-2.278C4.308,1.417,4.821,1.417,5.135,1.73  L11.405,8c0.314,0.314,0.828,0.314,1.141,0.001l6.276-6.267c0.312-0.312,0.826-0.312,1.141,0L22.245,4.015z"/></svg>',
  '<svg enable-background="new 0 0 24 24" height="14" width="14"  viewBox="0 0 24 24" xml:space="preserve" ><path class="tabulator-cross" d="M22.245,4.015c0.313,0.313,0.313,0.826,0,1.139l-6.276,6.27c-0.313,0.312-0.313,0.826,0,1.14l6.273,6.272  c0.313,0.313,0.313,0.826,0,1.14l-2.285,2.277c-0.314,0.312-0.828,0.312-1.142,0l-6.271-6.271c-0.313-0.313-0.828-0.313-1.141,0  l-6.276,6.267c-0.313,0.313-0.828,0.313-1.141,0l-2.282-2.28c-0.313-0.313-0.313-0.826,0-1.14l6.278-6.269  c0.313-0.312,0.313-0.826,0-1.14L1.709,5.147c-0.314-0.313-0.314-0.827,0-1.14l2.284-2.278C4.308,1.417,4.821,1.417,5.135,1.73  L11.405,8c0.314,0.314,0.828,0.314,1.141,0.001l6.276-6.267c0.312-0.312,0.826-0.312,1.141,0L22.245,4.015z"/></svg>',
]

type TickCrossCellState = {
  token: boolean
  gesture: number
  clickSeen: boolean
  duplicateClick: boolean
  pendingCommit: (() => void) | null
  bound: boolean
  keyHandler: ((e: KeyboardEvent) => void) | null
}

const tickCrossCellState = new WeakMap<HTMLElement, TickCrossCellState>()
let tickCrossGestureCell: HTMLElement | null = null
let tickCrossGestureId = 0
let tickCrossDocumentBound = false
let tickCrossRestore: {cell: any, key: string} | null = null

function tickCrossState(cellEl: HTMLElement): TickCrossCellState {
  let state = tickCrossCellState.get(cellEl)
  if (state == null) {
    state = {token: false, gesture: 0, clickSeen: false, duplicateClick: false, pendingCommit: null, bound: false, keyHandler: null}
    tickCrossCellState.set(cellEl, state)
  }
  return state
}

function tickCrossConsumeDuplicateClick(cellEl: HTMLElement): boolean {
  const state = tickCrossCellState.get(cellEl)
  if (state == null || !state.duplicateClick) {
    return false
  }
  state.duplicateClick = false
  return true
}

// Strings keep their type so string-typed DataFrame columns accept the edit.
function tickCrossCommitValue(original: any, checked: boolean): any {
  if (typeof original !== "string") {
    return checked
  }
  if (original === "1" || original === "0") {
    return checked ? "1" : "0"
  }
  if (original === "True" || original === "False") {
    return checked ? "True" : "False"
  }
  return checked ? "true" : "false"
}

function tickCrossParamsObject(params: any): any | null {
  if (params == null) {
    return {}
  }
  if (typeof params === "function") {
    return null
  }
  return params
}

function tickCrossElementIsDefault(value: any, defaults: string[]): boolean {
  return value === undefined || defaults.includes(value)
}

function isCustomTickCrossPath(tab_column: any): boolean {
  if (tab_column.formatter !== "tickCross" || tab_column.editor !== "tickCross") {
    return false
  }
  const formatterParams = tickCrossParamsObject(tab_column.formatterParams)
  const editorParams = tickCrossParamsObject(tab_column.editorParams)
  if (formatterParams == null || editorParams == null) {
    return false
  }
  if (formatterParams.allowEmpty || formatterParams.allowTruthy || editorParams.allowEmpty || editorParams.allowTruthy) {
    return false
  }
  if (formatterParams.tristate || editorParams.tristate) {
    return false
  }
  if (
    Object.hasOwn(formatterParams, "trueValue") || Object.hasOwn(formatterParams, "falseValue") ||
    Object.hasOwn(editorParams, "trueValue") || Object.hasOwn(editorParams, "falseValue") ||
    Object.hasOwn(editorParams, "indeterminateValue")
  ) {
    return false
  }
  if (!tickCrossElementIsDefault(formatterParams.tickElement, TICK_CROSS_DEFAULT_TICKS)) {
    return false
  }
  if (!tickCrossElementIsDefault(formatterParams.crossElement, TICK_CROSS_DEFAULT_CROSSES)) {
    return false
  }
  return true
}

function tickCrossDisplayChecked(value: any): boolean {
  return value === true || value === "true" || value === "True" || value === 1 || value === "1"
}

function applyTickCrossElementAttributes(input: HTMLInputElement, editorParams: any): void {
  const attributes = editorParams?.elementAttributes
  if (attributes == null || typeof attributes !== "object") {
    return
  }
  for (const rawKey in attributes) {
    if (rawKey.charAt(0) === "+") {
      const key = rawKey.slice(1)
      input.setAttribute(key, `${input.getAttribute(key) ?? ""}${attributes[rawKey]}`)
    } else {
      input.setAttribute(rawKey, attributes[rawKey])
    }
  }
}

function bindTickCrossDocumentListeners(): void {
  if (tickCrossDocumentBound) {
    return
  }
  tickCrossDocumentBound = true
  document.addEventListener("mouseup", () => {
    const cellEl = tickCrossGestureCell
    if (cellEl == null) {
      return
    }
    const state = tickCrossState(cellEl)
    const gesture = state.gesture
    setTimeout(() => {
      if (state.gesture === gesture && !state.clickSeen && state.token) {
        state.token = false
      }
    }, 0)
  })
  document.addEventListener("pointercancel", () => {
    const cellEl = tickCrossGestureCell
    if (cellEl == null) {
      return
    }
    const state = tickCrossState(cellEl)
    if (state.token) {
      state.token = false
    }
  })
  document.addEventListener("keyup", (e: KeyboardEvent) => {
    if (tickCrossRestore == null || e.key !== tickCrossRestore.key) {
      return
    }
    const cell = tickCrossRestore.cell
    tickCrossRestore = null
    cell.edit()
  })
}

function bindTickCrossCell(cellEl: HTMLElement): void {
  const state = tickCrossState(cellEl)
  if (state.bound) {
    return
  }
  state.bound = true
  bindTickCrossDocumentListeners()
  cellEl.addEventListener("mousedown", (e: MouseEvent) => {
    if (e.button !== 0) {
      return
    }
    tickCrossGestureId += 1
    state.gesture = tickCrossGestureId
    state.token = true
    state.clickSeen = false
    tickCrossGestureCell = cellEl
  })
  cellEl.addEventListener("click", () => {
    state.clickSeen = true
    if (state.pendingCommit != null) {
      const commit = state.pendingCommit
      // edit() already emitted cellClick for this mouse open; the event must
      // still bubble so Tabulator emits rowClick for row selection.
      state.duplicateClick = true
      setTimeout(() => {
        state.duplicateClick = false
      }, 0)
      setTimeout(() => {
        if (state.pendingCommit === commit) {
          commit()
        }
      }, 0)
    } else if (state.token) {
      state.token = false
    }
  })
}

function createTickCrossCheckbox(checked: boolean, disabled: boolean, editorParams: any, title: string): HTMLInputElement {
  const input = document.createElement("input")
  input.setAttribute("type", "checkbox")
  input.checked = checked
  input.disabled = disabled
  input.tabIndex = -1
  applyTickCrossElementAttributes(input, editorParams)
  if (input.getAttribute("aria-label") == null) {
    input.setAttribute("aria-label", title)
  }
  return input
}

function tickCrossFormatter(cell: any, editorParams: any, columnEditable: (cell: any) => boolean, title: string): HTMLInputElement {
  const cellEl = cell.getElement()
  bindTickCrossCell(cellEl)
  const input = createTickCrossCheckbox(
    tickCrossDisplayChecked(cell.getValue()),
    !columnEditable(cell),
    editorParams,
    title,
  )
  // The opening click must hit the cell so Tabulator can open the editor.
  input.style.pointerEvents = "none"
  return input
}

function tickCrossEditorFactory(columnEditable: (cell: any) => boolean, editorParams: any, title: string) {
  return function(this: any, cell: any, onRendered: any, success: any, cancel: any) {
    const cellEl = cell.getElement()
    const state = tickCrossState(cellEl)
    const mouseOpen = state.token
    state.token = false
    if (state.keyHandler != null) {
      cellEl.removeEventListener("keydown", state.keyHandler)
      state.keyHandler = null
    }
    const original = cell.getValue()
    const input = createTickCrossCheckbox(
      tickCrossDisplayChecked(original),
      !columnEditable(cell),
      editorParams,
      title,
    )
    input.tabIndex = 0
    input.style.marginTop = "5px"
    input.style.boxSizing = "border-box"
    let finished = false

    const stillEditing = (): boolean => cellEl.classList.contains("tabulator-editing")

    const releaseKeys = (): void => {
      if (state.keyHandler != null) {
        cellEl.removeEventListener("keydown", state.keyHandler)
        state.keyHandler = null
      }
    }

    const commit = (value: boolean, restoreKey: string | null): void => {
      if (finished) {
        return
      }
      if (!columnEditable(cell)) {
        finished = true
        state.pendingCommit = null
        releaseKeys()
        cancel()
        return
      }
      success(tickCrossCommitValue(original, value))
      if (stillEditing()) {
        return
      }
      finished = true
      state.pendingCommit = null
      releaseKeys()
      if (restoreKey != null) {
        tickCrossRestore = {cell, key: restoreKey}
      }
    }

    if (mouseOpen) {
      state.pendingCommit = () => {
        if (!stillEditing()) {
          state.pendingCommit = null
          return
        }
        input.checked = !input.checked
        commit(input.checked, null)
      }
    }

    input.addEventListener("change", () => {
      commit(input.checked, null)
    })
    input.addEventListener("blur", () => {
      commit(input.checked, null)
    })
    const onKeyDown = (e: KeyboardEvent): void => {
      if (e.key === " " || e.key === "Enter") {
        e.preventDefault()
        e.stopPropagation()
        if (e.key === " ") {
          input.checked = !input.checked
        }
        commit(input.checked, e.key)
      } else if (e.key === "Escape") {
        e.preventDefault()
        finished = true
        state.pendingCommit = null
        releaseKeys()
        cancel()
      }
    }
    input.addEventListener("keydown", onKeyDown)
    state.keyHandler = onKeyDown
    cellEl.addEventListener("keydown", onKeyDown)

    onRendered(() => {
      if (cell.getType() === "cell") {
        input.focus({preventScroll: true})
      }
    })
    return input
  }
}

const datetimeEditor = function(cell: any, onRendered: any, success: any, cancel: any) {
  //cell - the cell component for the editable cell
  //onRendered - function to call when the editor has been rendered
  //success - function to call to pass the successfully updated value to Tabulator
  //cancel - function to call to abort the edit and return to a normal cell

  //create and style input
  const rawValue = cell.getValue()
  const opts = {zone: new (window as any).luxon.IANAZone("UTC")}
  let cellValue: any
  if (rawValue === "NaN" || rawValue === null) {
    cellValue = null
  } else {
    cellValue = (window as any).luxon.DateTime.fromMillis(rawValue, opts).toFormat("yyyy-MM-dd'T'T")
  }
  const input = document.createElement("input")

  input.setAttribute("type", "datetime-local")

  input.style.padding = "4px"
  input.style.width = "100%"
  input.style.boxSizing = "border-box"

  input.value = cellValue

  onRendered(() => {
    input.focus()
    input.style.height = "100%"
  })

  function onChange() {
    const new_val = (window as any).luxon.DateTime.fromFormat(input.value, "yyyy-MM-dd'T'T", opts).toMillis()
    if (new_val != cellValue) {
      success(new_val)
    } else {
      cancel()
    }
  }

  //submit new value on blur or change
  input.addEventListener("blur", onChange)

  //submit new value on enter
  input.addEventListener("keydown", (e) => {
    if (e.key == "Enter") {
      setTimeout(onChange, 100)
    }

    if (e.key == "Escape") {
      setTimeout(cancel, 100)
    }
  })

  return input
}

function is_spec(obj: any): boolean {
  return !(obj instanceof Model)
}

// Maps Bokeh CellEditor specs onto native Tabulator editors
function apply_editor_spec(tab_column: any, editor: any): void {
  switch (editor.type) {
    case "StringEditor":
      if (editor.completions.length > 0) {
        tab_column.editor = "list"
        tab_column.editorParams = {values: editor.completions, autocomplete: true, listOnEmpty: true}
      } else {
        tab_column.editor = "input"
      }
      break
    case "TextEditor":
      tab_column.editor = "textarea"
      break
    case "IntEditor":
    case "NumberEditor":
      tab_column.editor = "number"
      tab_column.editorParams = {step: editor.step}
      tab_column.validator = editor.type === "IntEditor" ? "integer" : "numeric"
      break
    case "CheckboxEditor":
      tab_column.editor = "tickCross"
      break
    case "DateEditor":
      tab_column.editor = dateEditor
      break
    case "SelectEditor":
      tab_column.editor = "list"
      tab_column.editorParams = {values: editor.options}
      break
    default:
      tab_column.editor = "input"
  }
}

const nestedEditor = function(cell: any, editorParams: any) {
  //cell - the cell component for the editable cell

  const row = cell.getRow().getData()
  let values = editorParams.options
  for (const i of editorParams.lookup_order) {
    values = row[i] in values ? values[row[i]] : []
    if (Array.isArray(values)) {
      break
    }
  }
  return values ? values : []
}

function page_counter(page_size: number, current_row: number, _page: number, total_rows: number | null): string {
  const total = total_rows ?? 0
  if (total === 0 || current_row === 0) {
    return `0–0 of ${total}`
  }
  const last = Math.min(current_row + page_size - 1, total)
  return `${current_row}–${last} of ${total}`
}

function find_column(group: any, field: string): any {
  if (group.columns != null) {
    for (const col of group.columns) {
      const found = find_column(col, field)
      if (found) {
        return found
      }
    }
  } else {
    return group.field === field ? group : null
  }
}

function clone_column(group: any): any {
  if (group.columns == null) {
    return {...group}
  }
  const group_columns = []
  for (const col of group.columns) {
    group_columns.push(clone_column(col))
  }
  return {...group, columns: group_columns}
}

const set_cache = new WeakMap<readonly number[], Set<number>>()

/** Tabulator queries membership once per row, so index arrays are looked up as sets. */
function as_set(indices: readonly number[]): Set<number> {
  let indices_set = set_cache.get(indices)
  if (indices_set === undefined) {
    indices_set = new Set(indices)
    set_cache.set(indices, indices_set)
  }
  return indices_set
}

/** Dicts with numeric keys deserialize as Maps, empty ones as plain objects. */
function lookup(mapping: any, key: any): any | null {
  if (mapping == null) {
    return null
  }
  return mapping instanceof Map ? (mapping.get(key) ?? null) : (mapping[key] ?? null)
}

function stream_length(data: Data): number | null {
  const columns: any[] = data instanceof Map ? [...data.values()] : Object.values(data)
  for (const column of columns) {
    return column.shape != null ? column.shape[0] : column.length
  }
  return null
}

/** Ignore Tabulator redraw after `after_resize` when `this.el` client size changes by at most this many pixels per axis. */
const EL_CLIENT_RESIZE_EPSILON_PX = 3

/**
 * Upper bound on waiting for `root.ready`. A view removed before its pending work
 * settles, e.g. a figure replaced before its scheduled paint, leaves the root's
 * ready chain pending forever, which would otherwise block every later redraw.
 */
const ROOT_READY_TIMEOUT_MS = 250
const RESIZE_BLOCKED_FRAMES = 10

export class DataTabulatorView extends HTMLBoxView {
  declare model: DataTabulator

  tabulator: any
  columns: Map<string, any> = new Map()
  container: HTMLDivElement | null = null
  _tabulator_cell_updating: boolean=false
  _pending_old_values: Map<string, any> = new Map()
  _updating_page: boolean = false
  _updating_expanded: boolean = false
  _updating_sort: boolean = false
  _updating_page_size: boolean = false
  _selection_updating: boolean = false
  _selection_pending: boolean = true
  _last_selected_row: any = null
  _initializing: boolean = true
  _lastVerticalScrollbarTopPosition: number = 0
  _lastHorizontalScrollbarLeftPosition: number = 0
  /** Bumped when `cell_styles` changes; cells styled with an older version are restyled when visible. */
  _styles_version: number = 0
  _styled_cells: WeakMap<HTMLElement, {version: number, props: string[]}> = new WeakMap()
  _building: boolean = false
  _pending_data: boolean = false
  /** A data update in flight; its `renderComplete` must not run `postUpdate` a second time. */
  _updating_data: boolean = false
  _redrawing: boolean = false
  _resized_columns: Map<string, number> = new Map()
  /** Coalesced resize redraw; waits for `this.root.ready` (Bokeh view async chain) before redrawing. */
  _resize_pending: boolean = false
  _resize_flush: Promise<void> | null = null
  _restore_scroll: boolean | "horizontal" | "vertical" = false
  _updating_scroll: boolean = false
  _pending_scroll_restores: number = 0
  _restored_scroll: {top: number, left: number} = {top: NaN, left: NaN}
  _is_scrolling: boolean = false
  _automatic_page_size: boolean = false
  _scrolled_x: boolean = false
  _last_after_resize_el_width: number | null = null
  _last_after_resize_el_height: number | null = null
  _fonts_loaded: (() => void) | null = null
  _tickCrossEditable: Map<string, (cell: any) => boolean> = new Map()

  override connect_signals(): void {
    super.connect_signals()
    const {
      configuration, layout, columns, groupby, visible, download,
      children, expanded, cell_styles, hidden_columns, page_size,
      page, max_page, frozen_rows, movable_columns, sorters, theme_classes,
      page_size_options, placeholder, row_count,
      editable,
    } = this.model.properties

    this.on_change([configuration, layout, groupby, movable_columns, page_size_options, placeholder], debounce(() => {
      this.invalidate_render()
    }, 20, false))

    this.on_change(columns, () => {
      if (this.tabulator == null) {
        return
      }
      this.tabulator.setColumns(this.getColumns())
      this.setHidden()
    })

    this.on_change(download, () => {
      const ftype = this.model.filename.endsWith(".json") ? "json" : "csv"
      this.tabulator?.download(ftype, this.model.filename)
    })

    this.on_change(children, () => this.renderChildren())

    this.on_change(expanded, () => {
      // Throwing before render would prevent sibling views from drawing row content.
      if (this.tabulator == null) {
        return
      }
      const expanded = as_set(this.model.expanded)
      // The first cell is the cell of the frozen _index column, the second
      // holds the expand icon, which must follow changes made from Python.
      for (const row of this.tabulator.rowManager.getRows()) {
        if (row.cells.length > 1) {
          row.cells[0].layoutElement()
          const is_expanded = expanded.has(row.data._index)
          row.cells[1].element.innerText = is_expanded ? "▼" : "►"
          row.cells[1].element.setAttribute("aria-expanded", String(is_expanded))
        }
      }
      // If content is embedded, views may not have been
      // rendered so if expanded is updated server side
      // we have to trigger a render
      if (this.model.embed_content && !this._updating_expanded) {
        this.renderChildren()
      }
    })

    this.on_change(cell_styles, () => {
      this._styles_version += 1
      this.setStyles()
    })
    this.on_change(hidden_columns, () => {
      if (this.tabulator == null) {
        return
      }
      this.setHidden()
      this.tabulator.columnManager.redraw(false)
    })
    this.on_change(page_size, () => this.setPageSize())
    this.on_change(page, () => {
      if (!this._updating_page) {
        this.setPage()
      }
    })
    this.on_change(visible, () => this.setVisibility())
    this.on_change(max_page, () => this.setMaxPage())
    this.on_change(frozen_rows, () => this.setFrozen())
    this.on_change(sorters, () => this.setSorters())
    this.on_change(theme_classes, () => {
      if (this.tabulator == null) {
        return
      }
      this.setCSSClasses(this.tabulator.element)
      // Row heights are cached, so a density class only applies after a full redraw.
      this.record_scroll()
      this._updating_scroll = true
      this.redraw()
      this._updating_scroll = false
      this.restore_scroll()
    })
    this.on_change(row_count, () => this.setRowCount())
    this.on_change(editable, () => this._refreshTickCrossDisabled())

    this.on_change(this.model.source.properties.data, () => {
      if (this.tabulator == null) {
        return
      }
      this._restore_scroll = "horizontal"
      this._selection_updating = true
      // The scroll event of a scroll just before may not have been handled yet.
      this.record_scroll()
      this._updating_scroll = true
      this._updating_data = true
      void this.setData().finally(() => {
        this._updating_data = false
      }).then(() => {
        this._selection_updating = false
        this.refitColumns()
        this.postUpdate()
        this.restore_scroll()
        if (this.model.pagination === "remote" && this.model.page_size == null) {
          this._request_resize_redraw()
        }
      })
    })
    // The streaming signal carries no payload; the document event also tells how
    // many rows were streamed and the rollover, which decide whether rows can be appended.
    const doc = this.model.document
    if (doc != null) {
      doc.on_change(this._on_document_change)
    } else {
      this.connect(this.model.source.streaming, () => this.addData(null, null))
    }
    this.connect(this.model.source.patching, (indices: unknown) => this.updateOrAddData(indices))
    this.connect(this.model.source.selected.change, () => this.setSelection())
    this.connect(this.model.source.selected.properties.indices.change, () => this.setSelection())
  }

  override disconnect_signals(): void {
    this.model.document?.remove_on_change(this._on_document_change)
    super.disconnect_signals()
  }

  private _on_document_change = (event: DocumentChangedEvent): void => {
    if (event instanceof ColumnsStreamedEvent && event.model === this.model.source && event.attr === "data") {
      this.addData(event.data, event.rollover ?? null)
    }
  }

  get groupBy(): boolean | ((data: any) => string) {
    const groupby = (data: any) => {
      const groups = []
      for (const g of this.model.groupby) {
        const group = `${g}: ${data[g]}`
        groups.push(group)
      }
      return groups.join(", ")
    }
    return (this.model.groupby.length > 0) ? groupby : false
  }

  get sorters(): any[] {
    const sorters = []
    if (this.model.sorters.length > 0) {
      sorters.push({column: "_index", dir: "asc"})
    }
    // Copy, the model array must not be reversed in place.
    for (const sort of [...this.model.sorters].reverse()) {
      sorters.push(sort.column === undefined ? {...sort, column: sort.field} : sort)
    }
    return sorters
  }

  override invalidate_render(): void {
    this.tabulator?.destroy()
    this.tabulator = null
    this._resized_columns.clear()
    this.rerender_()
  }

  refitColumns(field?: string): void {
    if (this._building || this.tabulator == null || !this.model.layout.startsWith("fit_data")) {
      return
    }
    if (field != null && this.model.layout !== "fit_data_stretch") {
      // Measuring a single column costs a fraction of re-measuring them all.
      const column = this.tabulator.getColumn(field)
      if (column != null && !this._resized_columns.has(field) && column.getDefinition().width == null) {
        column.setWidth(true)
      }
      return
    }
    this.tabulator.columnManager.layoutRefresh(true)
    // The refit discards the widths of columns the user has dragged.
    for (const [name, width] of this._resized_columns) {
      this.tabulator.getColumn(name)?.setWidth(width)
    }
  }

  redraw(columns: boolean = true, rows: boolean = true): void {
    if (this._building || this.tabulator == null || this._redrawing) {
      return
    }
    this._redrawing = true
    if (columns && (this.tabulator.columnManager.element != null)) {
      this.tabulator.columnManager.redraw(true)
    }
    if (rows && (this.tabulator.rowManager.renderer != null)) {
      this.tabulator.rowManager.redraw(true)
      this.setStyles()
    }
    this._redrawing = false
    this._restore_scroll = true
  }

  get is_drawing(): boolean {
    return this._building || this._redrawing || !this.has_finished()
  }

  override after_layout(): void {
    super.after_layout()
    if (this.tabulator != null && this._initializing && !this.is_drawing) {
      this._initializing = false
      if (this._selection_pending) {
        this.setSelection()
      }
      this._request_resize_redraw()
    }
  }

  override after_resize(): void {
    super.after_resize()
    if (this._is_scrolling || this._initializing || this.is_drawing) {
      return
    }
    const w = this.el.clientWidth
    const h = this.el.clientHeight
    if (
      this._last_after_resize_el_width !== null &&
      this._last_after_resize_el_height !== null &&
      Math.abs(w - this._last_after_resize_el_width) <= EL_CLIENT_RESIZE_EPSILON_PX &&
      Math.abs(h - this._last_after_resize_el_height) <= EL_CLIENT_RESIZE_EPSILON_PX
    ) {
      return
    }
    this._last_after_resize_el_width = w
    this._last_after_resize_el_height = h
    this._request_resize_redraw()
  }

  /**
   * Defer Tabulator redraw until the Bokeh root view’s `ready` promise settles — it chains async
   * work from connected signals (similar in spirit to waiting out `has_finished` / layout churn)
   * without polling `root.is_idle`.
   */
  private _request_resize_redraw(): void {
    this._resize_pending = true
    if (this._resize_flush !== null) {
      return
    }
    this._resize_flush = this._flush_resize_when_root_ready()
    void this._resize_flush.finally(() => {
      this._resize_flush = null
      if (this._resize_pending) {
        this._request_resize_redraw()
      }
    })
  }

  private async _flush_resize_when_root_ready(): Promise<void> {
    let blocked = 0
    while (true) {
      if (!this._resize_pending) {
        return
      }
      await Promise.race([
        this.root.ready,
        new Promise((resolve) => setTimeout(resolve, ROOT_READY_TIMEOUT_MS)),
      ])
      // `remove()` can clear `_resize_pending` while awaiting `root.ready`.
      /* eslint-disable-next-line @typescript-eslint/no-unnecessary-condition -- cleared asynchronously in `remove()` */
      if (!this._resize_pending) {
        continue
      }
      if (
        this._is_scrolling ||
        this._initializing ||
        this.container === null ||
        this.is_drawing ||
        this._has_active_editor() ||
        !this.stylesheets_settled
      ) {
        // `root.ready` is usually already resolved, so a blocking condition that persists
        // would otherwise spin this loop; back off once it outlasts a few frames.
        await (blocked++ < RESIZE_BLOCKED_FRAMES ? paint() : delay(ROOT_READY_TIMEOUT_MS))
        continue
      }
      this._resize_pending = false
      this._resize_redraw()
      return
    }
  }

  _resize_redraw(): void {
    if (this._initializing || this.container === null || this._building || this._has_active_editor()) {
      return
    }
    const width = this.container.clientWidth
    const height = this.container.clientHeight
    if (!(width > 0 && height > 0)) {
      return
    }
    this.record_scroll()
    this._updating_scroll = true
    this.redraw(true, true)
    this._updating_scroll = false
    this._pending_scroll_restores += 1
    requestAnimationFrame(() => {
      this._initializing = false
      if (this._selection_pending) {
        this.setSelection()
      }
      this._pending_scroll_restores -= 1
      this.restore_scroll()
      this.recompute_page_size()
    })
  }

  private _has_active_editor(): boolean {
    if (this.container === null) {
      return false
    }
    // Tabulator marks the edited cell with `tabulator-editing` while an editor is active.
    // A header filter list is a popup outside the cell, which a redraw would close.
    // A popup left behind hidden must not hold the redraw back forever.
    const filter_lists = [...this.shadow_el.querySelectorAll(".tabulator-edit-list")]
    return (
      this.container.querySelector(".tabulator-editing") !== null ||
      filter_lists.some((el) => el instanceof HTMLElement && el.offsetParent !== null)
    )
  }

  override stylesheets(): StyleSheetLike[] {
    return [...super.stylesheets(), tabulator_css]
  }

  setCSSClasses(el: HTMLDivElement): void {
    el.className = "pnx-tabulator tabulator"
    for (const cls of this.model.theme_classes) {
      el.classList.add(cls)
    }
    el.classList.toggle("pnx-scrolled-x", this._scrolled_x)
  }

  override remove(): void {
    this.unwatch_fonts()
    this._resize_pending = false
    this._last_after_resize_el_width = null
    this._last_after_resize_el_height = null
    this.tabulator?.destroy()
    this.tabulator = null
    super.remove()
  }

  override render(): void {
    this.tabulator?.destroy()
    super.render()
    this._last_after_resize_el_width = null
    this._last_after_resize_el_height = null
    this._initializing = true
    this._building = true
    const container = div({style: {display: "contents"}})
    const el = div({style: {width: "100%", height: "100%", visibility: "hidden"}})
    this.container = el
    this.setCSSClasses(el)
    container.appendChild(el)
    this.shadow_el.appendChild(container)

    const configuration = this.getConfiguration()
    this.tabulator = new Tabulator(el, configuration)
    this.watch_stylesheets()
    this.watch_fonts()
    this.init_callbacks()
  }

  /**
   * Column widths are measured from the rendered text, so a web font that
   * finishes loading after the table was built leaves them too narrow.
   */
  watch_fonts(): void {
    this.unwatch_fonts()
    this._fonts_loaded = () => this._request_resize_redraw()
    document.fonts.addEventListener("loadingdone", this._fonts_loaded)
  }

  unwatch_fonts(): void {
    if (this._fonts_loaded !== null) {
      document.fonts.removeEventListener("loadingdone", this._fonts_loaded)
      this._fonts_loaded = null
    }
  }

  override style_redraw(): void {
    if (this.tabulator == null) {
      return
    }
    if (!this._initializing && !this._building) {
      this.redraw()
    }
    this.setVisibility()
  }

  /**
   * The table stays hidden until it is built and its stylesheets have settled,
   * otherwise its unstyled, unmeasured layout flashes before the final one.
   */
  setVisibility(): void {
    if (this.tabulator == null) {
      return
    }
    const ready = !this._building && this.stylesheets_settled
    this.tabulator.element.style.visibility = this.model.visible && ready ? "visible" : "hidden"
  }

  tableInit(): void {
    this._building = true
    // Patch the ajax request and page data parsing methods
    const ajax = this.tabulator.modules.ajax
    ajax.sendRequest = (_url: any, params: any, _config: any) => {
      return this.requestPage(params.page, params.sort)
    }
    const page = this.tabulator.modules.page
    page._parseRemoteData = (): boolean => {
      return false
    }
    if (this.model.pagination === "remote") {
      const sort = this.tabulator.modules.sort
      const refreshSort = sort.refreshSort.bind(sort)
      sort.refreshSort = () => {
        // Tabulator resets the page when a remote reload does not come from the paginator.
        const dataChanging = page.dataChanging
        page.dataChanging = true
        try {
          refreshSort()
        } finally {
          page.dataChanging = dataChanging
        }
      }
    }
  }

  init_callbacks(): void {
    // Initialization
    this.tabulator.on("tableBuilding", () => this.tableInit())
    this.tabulator.on("tableBuilt", () => this.tableBuilt())

    // Rendering callbacks
    this.tabulator.on("selectableRowsCheck", (row: any) => {
      const selectable = this.model.selectable_rows
      return (selectable == null) || as_set(selectable).has(row._row.data._index)
    })
    this.tabulator.on("tooltips", (cell: any) => {
      return `${cell.getColumn().getField()}: ${cell.getValue()}`
    })
    // Rows scrolled back into view reuse their elements, so restyle them when `cell_styles` changed since.
    this.tabulator.on("scrollVertical", () => this.setStyles())

    // Sync state with model
    this.tabulator.on("rowSelectionChanged", (data: any, rows: any, selected: any, deselected: any) => {
      this.rowSelectionChanged(data, rows, selected, deselected)
    })
    this.tabulator.on("rowClick", (e: any, row: any) => this.rowClicked(e, row))
    this.tabulator.on("cellEdited", (cell: any) => this.cellEdited(cell))
    this.tabulator.on("columnResized", (column: any) => this._resized_columns.set(column.getField(), column.getWidth()))
    this.tabulator.on("dataFiltering", (filters: any) => {
      this.record_scroll()
      this.model.filters = filters
    })
    this.tabulator.on("dataFiltered", (_: any, rows: any[]) => {
      if (this._building) {
        return
      }
      // Ensure that after filtering empty scroll renders
      if (rows.length === 0) {
        this.tabulator.rowManager.renderEmptyScroll()
      }
      if (this.model.pagination != null) {
        // Ensure that after filtering the page is updated
        this.updatePage(this.tabulator.getPage())
      }
    })
    this.tabulator.on("pageLoaded", (pageno: number) => {
      this.updatePage(pageno)
    })
    this.tabulator.on("pageSizeChanged", (size: number) => {
      // Fired just before Tabulator rebuilds the selector from this list.
      this.setPageSizeSelector(size)
      if (this._initializing || this.model.page_size_options.length === 0 || size === this.page_size) {
        return
      }
      this._automatic_page_size = false
      this.model.page_size = size
    })
    this.tabulator.on("renderComplete", () => {
      if (this._building || this._updating_data) {
        return
      }
      this.postUpdate()
    })
    this.tabulator.on("dataSorting", (sorters: any[]) => {
      const sorts = []
      for (const s of sorters) {
        if (s.field !== "_index") {
          sorts.push({field: s.field, dir: s.dir})
        }
      }
      if (this.model.pagination !== "remote") {
        this._updating_sort = true
        this.model.sorters = sorts.reverse()
        this._updating_sort = false
      }
    })
  }

  tableBuilt(): void {
    this.setSelection()
    this.renderChildren()
    this.setStyles()

    // Track scrolling position and active scroll
    const holder = this.shadow_el.querySelector(".tabulator-tableholder")
    let scroll_timeout: ReturnType<typeof setTimeout> | undefined
    if (holder) {
      holder.addEventListener("scroll", () => {
        const scrolled_x = holder.scrollLeft > 0
        if (scrolled_x !== this._scrolled_x) {
          this._scrolled_x = scrolled_x
          this.tabulator.element.classList.toggle("pnx-scrolled-x", scrolled_x)
        }
        this.record_scroll()
        this._is_scrolling = true
        clearTimeout(scroll_timeout)
        scroll_timeout = setTimeout(() => {
          this._is_scrolling = false
        }, 200)
      })
    }

    if (this.model.pagination === "remote") {
      this.setRemotePage()
    } else if (this.model.pagination === "local") {
      this.setMaxPage()
      this.tabulator.setPage(this.model.page)
    }
    this._initializing = this._building = false
    this.setVisibility()
    if (this._pending_data) {
      this._updating_data = true
      void this.setData().finally(() => {
        this._updating_data = false
      }).then(() => this.postUpdate())
    }
    this._request_resize_redraw()
  }

  get page_size(): number {
    return this.model.page_size ?? this.model.initial_page_size
  }

  recompute_page_size(): void {
    if (!this.model.pagination || (this.model.page_size !== null && !this._automatic_page_size) || this._initializing || !this.tabulator) {
      return
    }
    if (this.model.pagination === "remote" && this.model.page_size == null) {
      // A resize between the size reset and the data update would measure the old page.
      const remaining = this.model.row_count - (this.model.page - 1) * this.page_size
      if (this.model.source.get_length() !== Math.min(this.page_size, remaining)) {
        return
      }
    }
    const holder = this.shadow_el.querySelector(".tabulator-tableholder")
    const table = this.shadow_el.querySelector(".tabulator-table")
    if (
      this.model.page_size != null &&
      this.model.page >= this.model.max_page &&
      table != null &&
      table.children.length < this.model.page_size
    ) {
      // Partial page: holder has shrunk to fit it, so its height doesn't
      // reflect full-page capacity. See https://github.com/holoviz/panel/issues/8737
      return
    }
    this._automatic_page_size = true
    const responsive = this.model.sizing_mode && (this.model.sizing_mode.includes("height") || this.model.sizing_mode.includes("both"))
    if (table != null && holder != null) {
      const table_height = holder.clientHeight
      let height = 0
      let page_size = null
      const heights = []
      for (let i = 0; i<table.children.length; i++) {
        const row_height = table.children[i].clientHeight
        heights.push(row_height)
        height += row_height
        if (height > table_height) {
          page_size = i
          if (responsive) {
            page_size -= 1
          }
          break
        }
      }
      if (heights.length === 0) {
        return
      }
      if (height < table_height) {
        page_size = table.children.length
        const remaining = table_height - height
        page_size += Math.floor(remaining / Math.min(...heights))
        if (responsive) {
          page_size -= 1
        }
      }
      this._updating_page_size = true
      try {
        this.model.page_size = Math.max(page_size || 1, 1)
      } finally {
        this._updating_page_size = false
      }
    }
  }

  requestPage(page: number, sorters: any[]): Promise<void> {
    return new Promise((resolve: any, reject: any) => {
      try {
        if (page != null && sorters != null) {
          this._updating_sort = true
          const sorts = []
          for (const s of sorters) {
            if (s.field !== "_index") {
              sorts.push({field: s.field, dir: s.dir})
            }
          }
          this.model.sorters = sorts
          this._updating_sort = false
          this._updating_page = true
          try {
            this.model.page = page || 1
          } finally {
            this._updating_page = false
          }
        }
        resolve([])
      } catch (err) {
        reject(err)
      }
    })
  }

  getLayout(): string {
    const layout = this.model.layout
    switch (layout) {
      case "fit_data":
        return "fitData"
      case "fit_data_fill":
        return "fitDataFill"
      case "fit_data_stretch":
        return "fitDataStretch"
      case "fit_data_table":
        return "fitDataTable"
      case "fit_columns":
        return "fitColumns"
    }
  }

  getConfiguration(): any {
    // Only use selectable mode if explicitly requested otherwise manually handle selections
    // Tabulator only skips marking rows as selectable (class and hover styling) for exactly false
    const selectableRows = this.model.select_mode === "toggle" ? true : (this.model.select_mode === false ? false : NaN)
    const configuration = {
      ...transformJsPlaceholders(this.model.configuration),
      index: "_index",
      nestedFieldSeparator: false,
      movableColumns: this.model.movable_columns,
      selectableRows,
      columns: this.getColumns(),
      initialSort: this.sorters,
      layout: this.getLayout(),
      pagination: this.model.pagination != null,
      paginationMode: this.model.pagination,
      paginationSize: this.page_size,
      paginationInitialPage: 1,
      popupContainer: this.model.container_popup && this.container,
      groupBy: this.groupBy,
      frozenRows: (row: any) => {
        return (this.model.frozen_rows.length > 0) ? as_set(this.model.frozen_rows).has(row._row.data._index) : false
      },
      rowFormatter: (row: any) => {
        this._style_row(row)
        this._render_row(row, false)
      },
    }
    if (this.model.max_height != null) {
      configuration.maxHeight = this.model.max_height
    }
    if (this.model.pagination === "remote") {
      configuration.ajaxURL = "http://panel.pyviz.org"
      configuration.sortMode = "remote"
    }
    if (this.model.pagination != null) {
      configuration.paginationCounter ??= page_counter
      if (this.model.page_size_options.length > 0) {
        configuration.paginationSizeSelector = this.pageSizeSelector(configuration.paginationSize)
      }
    }
    if (this.model.placeholder) {
      // Tabulator inserts string placeholders as HTML, so pass an element holding the text.
      const placeholder = document.createElement("div")
      placeholder.classList.add("tabulator-placeholder-contents")
      placeholder.textContent = this.model.placeholder
      configuration.placeholder = placeholder
    }
    const data = this.getData()
    return {
      ...configuration,
      data,
    }
  }

  get_child(idx: number): LayoutDOM | null {
    if (this.model.children instanceof Map) {
      return this.model.children.get(idx) || null
    }
    return null
  }

  override get child_models(): LayoutDOM[] {
    const children: LayoutDOM[] = []
    for (const idx of this.model.expanded) {
      const child = this.get_child(idx)
      if (child != null) {
        children.push(child)
      }
    }
    return children
  }

  get row_index(): Map<number, any> {
    const lookup = new Map()
    for (const row of this.tabulator?.getRows() ?? []) {
      const index = row._row?.data._index
      if (index != null) {
        lookup.set(index, row)
      }
    }
    return lookup
  }

  async renderChildren(): Promise<void> {
    const table = this.tabulator
    if (table == null) {
      return
    }
    // `expanded` and `children` often change together, so wait until both did.
    await Promise.resolve()
    await this.build_child_views()
    if (table !== this.tabulator) {
      return
    }
    const lookup = this.row_index
    const expanded = this.model.expanded
    for (const index of expanded) {
      const row = lookup.get(index)
      if (row != null) {
        this._render_row(row, index === expanded[expanded.length-1])
      }
    }
  }

  /** Like `has_finished` but ignores the row content, which may only finish once it is drawn. */
  _table_finished(): boolean {
    return this._has_finished && (!this.is_layout_root || (this as any)._layout_computed)
  }

  _render_row(row: any, resize: boolean = true): void {
    const index = row._row?.data._index
    if (!as_set(this.model.expanded).has(index)) {
      return
    }
    const model = this.get_child(index)
    const view = model == null ? null : this._child_views.get(model)
    if (view == null) {
      return
    }
    const table = this.tabulator
    schedule_when(() => {
      const rowEl = row.getElement()
      // The row or its content may have been replaced since this was scheduled.
      if (table !== this.tabulator || !rowEl || model !== this.get_child(index)) {
        return
      }
      const neg_margin = rowEl.style.paddingLeft ? `-${rowEl.style.paddingLeft}` : "0"
      const prev_child = rowEl.children[rowEl.children.length-1]
      let viewEl
      if (prev_child != null && prev_child.className == "row-content") {
        viewEl = prev_child
        if (viewEl.children.length && viewEl.children[0] === view.el) {
          return
        }
      } else {
        const bg = getComputedStyle(this.tabulator.element.children[1].children[0]).backgroundColor
        viewEl = div({class: "row-content", style: {background_color: bg, margin_left: neg_margin, max_width: "100%", overflow_x: "hidden"}})
        rowEl.appendChild(viewEl)
      }
      display(view.el)
      viewEl.appendChild(view.el)
      if (view.shadow_el.children.length === 0) {
        this.rerender_(view)
      }
      if (resize) {
        this._update_children()
        this.resize_table()
      }
    }, () => this._table_finished())
  }

  resize_table(): void {
    if (this.tabulator.rowManager.renderer != null) {
      try {
        this.tabulator.rowManager.adjustTableSize()
      } catch (e) {}
    }
    this.invalidate_layout()
  }

  _expand_render(cell: any): string {
    const index = cell._cell.row.data._index
    const expanded = as_set(this.model.expanded).has(index)
    cell.getElement().setAttribute("aria-expanded", String(expanded))
    return expanded ? "▼" : "►"
  }

  _update_expand(cell: any): void {
    const index = cell._cell.row.data._index
    const expanded = [...this.model.expanded]
    if (!expanded.includes(index)) {
      expanded.push(index)
    } else {
      const exp_index = expanded.indexOf(index)
      const removed = expanded.splice(exp_index, 1)[0]
      const model = this.get_child(removed)
      if (model != null) {
        const view = this._child_views.get(model)
        if (view !== undefined && view.el != null) {
          undisplay(view.el)
        }
      }
    }
    this._updating_expanded = true
    this.model.expanded = expanded
    this._updating_expanded = false
    if (!expanded.includes(index)) {
      return
    }
    let ready = true
    for (const idx of this.model.expanded) {
      if (this.get_child(idx) == null) {
        ready = false
        break
      }
    }
    if (ready) {
      this.renderChildren()
    }
  }

  getData(): any[] {
    const cds = this.model.source
    let data: any[]
    if (cds === null || (cds.columns().length === 0)) {
      data = []
    } else {
      data = transform_cds_to_records(cds, true)
    }
    if (this.model.configuration.dataTree) {
      data = group_data(data, this.model.columns, this.model.indexes, this.model.aggregators)
    }
    return data
  }

  getColumns(): any {
    this.columns = new Map()
    this._tickCrossEditable = new Map()
    const config_columns: (any[] | undefined) = transformJsPlaceholders(this.model.configuration?.columns)
    const columns = []
    columns.push({field: "_index", frozen: true, visible: false})
    if (config_columns != null) {
      for (const column of config_columns) {
        const new_column = clone_column(column)
        if (column.formatter === "expand") {
          const expand = {
            hozAlign: "center",
            cssClass: "pnx-expand",
            headerSort: false,
            cellClick: (_: any, cell: any) => {
              this._update_expand(cell)
            },
            formatter: (cell: any) => {
              return this._expand_render(cell)
            },
            width: 40,
            frozen: true,
          }
          columns.push(expand)
        } else {
          if (new_column.formatter === "rowSelection") {
            new_column.cellClick = (_: any, cell: any) => {
              cell.getRow().toggleSelect()
            }
          }
          columns.push(new_column)
        }
      }
    }
    for (const column of this.model.columns) {
      let tab_column: any = null
      if (config_columns != null) {
        for (const col of columns) {
          tab_column = find_column(col, column.field)
          if (tab_column != null) {
            break
          }
        }
      }
      if (tab_column == null) {
        tab_column = {field: column.field}
      }
      const explicitTwoStateTickCross = isCustomTickCrossPath(tab_column)
      this.columns.set(column.field, tab_column)
      if (tab_column.title == null) {
        tab_column.title = column.title
      }
      if (tab_column.headerTooltip === undefined) {
        tab_column.headerTooltip = true
      }
      if (tab_column.width == null && column.width != null && column.width != 0) {
        tab_column.width = column.width
      }
      if (tab_column.formatter == null && column.formatter != null) {
        tab_column.formatter = this._get_formatter(column.formatter)
      }
      if (tab_column.sorter == "timestamp") {
        tab_column.sorter = timestampSorter
      }
      if (tab_column.sorter === undefined) {
        tab_column.sorter = "string"
      }
      const editor: any = column.editor
      const has_editor = editor != null && (is_spec(editor) ? editor.type !== "CellEditor" : editor.default_view != null)
      if (tab_column.editor != null) {
        if (tab_column.editor === "date") {
          tab_column.editor = dateEditor
        } else if (tab_column.editor === "datetime") {
          tab_column.editor = datetimeEditor
        } else if (tab_column.editor === "nested") {
          tab_column.editorParams.valuesLookup = (cell: any) => {
            return nestedEditor(cell, tab_column.editorParams)
          }
          tab_column.editor = "list"
        }
      } else if (has_editor && !is_spec(editor)) {
        tab_column.editor = (cell: any, onRendered: any, success: any, cancel: any) => {
          this.renderEditor(column, cell, onRendered, success, cancel)
        }
      } else if (has_editor) {
        apply_editor_spec(tab_column, editor)
      }
      tab_column.visible = (tab_column.visible != false && !this.model.hidden_columns.includes(column.field))
      const originalEditable = tab_column.editable
      if (isFunction(originalEditable)) {
        tab_column.editable = (cell: any) => (this.model.editable && has_editor && originalEditable(cell))
      } else if (isBoolean(originalEditable)) {
        tab_column.editable = () => (this.model.editable && has_editor && originalEditable)
      } else {
        tab_column.editable = () => (this.model.editable && has_editor)
      }
      if (tab_column.headerFilter) {
        if (isBoolean(tab_column.headerFilter) && isString(tab_column.editor)) {
          tab_column.headerFilter = tab_column.editor
          tab_column.headerFilterParams = tab_column.editorParams
        }
      }
      if (explicitTwoStateTickCross) {
        const columnEditable = tab_column.editable
        const editorParams = tab_column.editorParams ?? {}
        const title = tab_column.title ?? column.field
        this._tickCrossEditable.set(column.field, columnEditable)
        tab_column.formatter = (cell: any) => tickCrossFormatter(cell, editorParams, columnEditable, title)
        tab_column.editor = tickCrossEditorFactory(columnEditable, editorParams, title)
      }
      for (const sort of this.model.sorters) {
        if (tab_column.field === sort.field) {
          tab_column.headerSortStartingDir = sort.dir
        }
      }
      tab_column.cellClick = (_: any, cell: any) => {
        if (explicitTwoStateTickCross && tickCrossConsumeDuplicateClick(cell.getElement())) {
          return
        }
        const index = cell.getData()._index
        const event = new CellClickEvent(column.field, index)
        this.model.trigger_event(event)
      }
      if (config_columns == null) {
        columns.push(tab_column)
      }
    }
    for (const col in this.model.buttons) {
      const button_formatter = () => {
        return this.model.buttons[col]
      }
      const button_column = {
        formatter: button_formatter,
        hozAlign: "center",
        cssClass: "pnx-button",
        headerSort: false,
        cellClick: (_: any, cell: any) => {
          const index = cell.getData()._index
          const event = new CellClickEvent(col, index)
          this.model.trigger_event(event)
        },
      }
      columns.push(button_column)
    }
    if (this.model.container_popup && (this.model.layout !== "fit_data_stretch")) {
      // We insert an empty last column to ensure select editor is rendered in correct position
      // see: https://github.com/holoviz/panel/issues/7295
      columns.push({width: 1, maxWidth: 1, minWidth: 1, resizable: false, cssClass: "empty", headerSort: false})
    }
    return columns
  }

  _get_formatter(formatter: any): any {
    if (!is_spec(formatter)) {
      // Custom Bokeh CellFormatter model compiled as an extension
      return (cell: any) => {
        const row = cell.getRow()
        const node = div()
        node.innerHTML = formatter.doFormat(row, cell, cell.getValue(), null, row.getData())
        return node.children[0]
      }
    } else if (formatter.type === "BooleanFormatter") {
      return "tickCross"
    }
    const format = cell_formatter(formatter)
    if (format == null) {
      return undefined
    }
    return (cell: any) => format(cell.getValue(), cell.getRow().getData())
  }

  renderEditor(column: any, cell: any, onRendered: any, success: any, cancel: any): any {
    const editor = column.editor
    const view = new editor.default_view({column, model: editor, parent: this, container: cell._cell.element})
    view.initialize()
    view.connect_signals()
    onRendered(() => {
      view.setValue(cell.getValue())
    })

    view.inputEl.addEventListener("input", () => {
      const value = view.serializeValue()
      const old_value = cell.getValue()
      const validation = view.validate()
      if (!validation.valid) {
        cancel(validation.msg)
      }
      if (old_value != null && typeof value != typeof old_value) {
        cancel("Mismatching type")
      } else {
        success(view.serializeValue())
      }
    })

    return view.inputEl
  }

  // Update table
  setData(): Promise<void> {
    if (this._initializing || this._building || !this.tabulator.initialized) {
      // The table keeps the data it was built with, so apply this once it is
      this._pending_data = true
      return Promise.resolve(undefined)
    }
    this._pending_data = false
    const data = this.getData()
    if (this.model.pagination != null) {
      return this.tabulator.rowManager.setData(data, true, false)
    } else {
      return this.tabulator.setData(data)
    }
  }

  /** Whether rows can be added or updated in place rather than rebuilding the whole table. */
  get can_update_in_place(): boolean {
    return (
      this.tabulator != null &&
      this.tabulator.initialized &&
      !this._initializing &&
      !this._building &&
      !this._pending_data &&
      !this.model.configuration.dataTree
    )
  }

  /**
   * Appends the streamed rows. Rolling over drops leading rows and shifts every
   * `_index`, so that case (and anything out of sync) rebuilds the table.
   */
  addData(streamed: Data | null, rollover: number | null): void {
    const table = this.tabulator
    if (table == null) {
      return
    }
    const rows = this.tabulator.rowManager.getRows()
    const last_row = rows[rows.length-1]
    const start = ((last_row?.data._index) || 0)
    const total = this.model.source.get_length() ?? 0
    const n_streamed = streamed == null ? null : stream_length(streamed)
    const append = (
      n_streamed != null &&
      this.can_update_in_place &&
      rows.length + n_streamed === total &&
      (rollover == null || total <= rollover)
    )
    this._updating_page = true
    let update: Promise<unknown>
    if (append) {
      this._updating_data = true
      try {
        this._append_rows(transform_cds_to_records(this.model.source, true, rows.length))
      } finally {
        this._updating_data = false
      }
      update = Promise.resolve()
    } else {
      update = this.setData()
    }
    void update.then(async () => {
      try {
        if (!this.model.follow || table !== this.tabulator) {
          return
        }
        if (this.model.pagination) {
          await table.setPage(Math.max(1, Math.ceil(table.rowManager.getDataCount() / this.page_size)))
          if (table !== this.tabulator) {
            return
          }
        }
        // With pagination the previous last row is often on an earlier page than
        // the one now shown, and Tabulator rejects scrolling to a row not displayed.
        const row = last_row ? this.tabulator.rowManager.findRow(start) : false
        if (row && this.tabulator.rowManager.getDisplayRows().includes(row)) {
          await this.tabulator.scrollToRow(start, "top", false)
        }
      } finally {
        this._updating_page = false
      }
    })
  }

  /**
   * Tabulator's `addData` copies the active rows array and, with pagination,
   * refreshes the whole data pipeline once per added row, which makes appending
   * a batch slower than rebuilding the table. This appends rows the way
   * `RowManager.addRows` does but refreshes once.
   */
  _append_rows(records: any[]): void {
    const manager = this.tabulator.rowManager
    // With pagination Tabulator places new rows on the current page unless the
    // preceding row is given explicitly.
    let after = this.model.pagination == null ? undefined : manager.rows[manager.rows.length - 1]
    const {setActiveRows, refreshActiveData} = manager
    manager.setActiveRows = () => {}
    manager.refreshActiveData = () => {}
    try {
      for (const record of records) {
        const row = manager.addRow(record, false, after, true)
        manager.dispatch("row-added", row, record, false, after)
        if (after !== undefined) {
          after = row
        }
      }
    } finally {
      manager.setActiveRows = setActiveRows
      manager.refreshActiveData = refreshActiveData
    }
    manager.setActiveRows(manager.activeRows)
    manager.refreshActiveData(false, false, true)
    manager.regenerateRowPositions()
    if (manager.displayRowsCount) {
      manager._clearPlaceholder()
    }
  }

  postUpdate(): void {
    this.setSelection()
    this.setStyles()
    // Tabulator also redraws by itself, e.g. when resized, resetting the scroll.
    const restore = this._restore_scroll || "horizontal"
    this.restore_scroll(restore !== "vertical", restore !== "horizontal")
    this._restore_scroll = false
  }

  /** Updates the patched rows in place; patches touching most rows rebuild the table instead. */
  updateOrAddData(indices: unknown): void {
    // To avoid double updating the tabulator data
    if (this._tabulator_cell_updating || this.tabulator == null) {
      return
    }
    const rows = this.tabulator.rowManager.getRows().length
    if (
      this.can_update_in_place &&
      // Tabulator does not regroup rows whose data is updated in place.
      !this.tabulator.options.groupBy &&
      isArray(indices) &&
      indices.length > 0 &&
      indices.length * 2 < rows &&
      indices.every(isNumber)
    ) {
      const records = transform_cds_rows_to_records(this.model.source, indices, true)
      if (records.length === indices.length) {
        // Rows updated in place are not re-sorted or re-filtered, refreshing
        // the filter re-runs the filter and sort stages of the data pipeline.
        const refresh = this.tabulator.getSorters().length > 0 || this.tabulator.getFilters(true).length > 0
        const table = this.tabulator
        table.updateData(records).then(() => {
          if (refresh && table === this.tabulator) {
            table.refreshFilter()
          }
          if (table === this.tabulator && this._tickCrossEditable.size > 0) {
            for (const index of indices as number[]) {
              this._refreshTickCrossDisabled(this._tickCrossRow(index))
            }
          }
        }).catch(() => {
          if (table === this.tabulator) {
            this.replaceData()
          }
        })
        return
      }
    }
    this.replaceData()
  }

  replaceData(): void {
    const inds = this.model.source.selected.indices
    this.record_scroll()
    this._updating_scroll = true

    // Temporarily set minHeight to avoid "scroll-to-top" issues caused
    // by Tabulator JS entirely destroying the table when .setData is called.
    // Inspired by https://github.com/olifolkerd/tabulator/issues/4155
    const {element} = this.tabulator
    const prev_minheight = element.style.minHeight
    element.style.minHeight = `${element.offsetHeight}px`

    const data = this.getData()
    this.tabulator.setData(data).then(() => {
      element.style.minHeight = prev_minheight
    })
    this._updating_scroll = false
    // Restore indices since updating data may have reset checkbox column
    this.model.source.selected.indices = inds
    this.restore_scroll()
  }

  setFrozen(): void {
    if (this.tabulator == null) {
      return
    }
    for (const row of this.model.frozen_rows) {
      this.tabulator.getRow(row).freeze()
    }
  }

  updatePage(pageno: number): void {
    if (this.model.pagination === "local" && this.model.page !== pageno && !this._updating_page) {
      this._updating_page = true
      this.model.page = pageno
      this._updating_page = false
      this.setStyles()
    }
  }

  setGroupBy(): void {
    this.tabulator.setGroupBy(this.groupBy)
  }

  setSorters(): void {
    if (this.tabulator == null || this._updating_sort) {
      return
    }
    this.tabulator.setSort(this.sorters)
  }

  /** Styles the rendered rows; rows rendered later are styled by the `rowFormatter`. */
  setStyles(): void {
    if (this.tabulator == null || this.tabulator.rowManager.renderer == null) {
      return
    }
    // Chained so frozen rows, which sit outside the scrolled rows, are included.
    for (const row of this.tabulator.rowManager.getVisibleRows(true, true)) {
      if (row.type === "row") {
        this._style_row(row.getComponent())
      }
    }
  }

  _style_row(row: any): void {
    const version = this._styles_version
    const index = row._row?.data._index
    const row_style = index == null ? null : lookup(this.model.cell_styles.data, index)
    for (const cell of row._row?.cells ?? []) {
      const element: HTMLElement | undefined = cell.element
      if (element == null) {
        continue
      }
      const styled = this._styled_cells.get(element)
      if (styled != null && styled.version === version) {
        continue
      }
      if (styled != null) {
        for (const prop of styled.props) {
          element.style.removeProperty(prop)
        }
        this._styled_cells.delete(element)
      }
      const style: any[] | null = lookup(row_style, cell.column.field)
      const props: string[] = []
      for (const s of style ?? []) {
        let prop, value
        if (isArray(s)) {
          [prop, value] = s
        } else if (!s.includes(":")) {
          continue
        } else {
          [prop, value] = s.split(":")
        }
        element.style.setProperty(prop, value.trimLeft())
        props.push(prop)
      }
      this._styled_cells.set(element, {version, props})
    }
  }

  setHidden(): void {
    for (const column of this.tabulator.getColumns()) {
      const col = column._column
      if ((col.field == "_index") || this.model.hidden_columns.includes(col.field)) {
        column.hide()
      } else {
        column.show()
      }
    }
  }

  setRowCount(): void {
    const page = this.tabulator?.modules.page
    if (page == null || this.model.pagination !== "remote") {
      return
    }
    // Remote pages are fetched by Panel, so Tabulator never learns the row count.
    page.remoteRowCountEstimate = this.model.row_count
    if (page.pageCounterElement != null) {
      page._setPageCounter(this.model.row_count)
    }
  }

  setRemotePage(): void {
    // Tabulator's public setters can request an intermediate page back from Python.
    const page = this.tabulator.modules.page
    page.max = Math.max(1, this.model.max_page)
    page.page = Math.max(1, Math.min(page.max, this.model.page))
    if (page.pagesElement) {
      page._setPageButtons()
    }
    this.setRowCount()
  }

  setMaxPage(): void {
    if (this.tabulator == null) {
      return
    }
    if (this.model.pagination === "remote") {
      this.setRemotePage()
      return
    }
    this.tabulator.setMaxPage(this.model.max_page)
    if (this.tabulator.modules.page.pagesElement) {
      this.tabulator.modules.page._setPageButtons()
    }
  }

  setPage(): void {
    if (this.tabulator == null) {
      return
    }
    if (this.model.pagination === "remote") {
      this.setRemotePage()
      return
    }
    this.tabulator.setPage(Math.min(this.model.max_page, this.model.page))
    if (this.model.pagination === "local") {
      this.setStyles()
    }
  }

  pageSizeSelector(size: number): number[] {
    // Tabulator prepends a missing current size to the list in place, so build a
    // new list each time, holding the options plus only the current size.
    const sizes = [...this.model.page_size_options]
    if (!sizes.includes(size)) {
      sizes.push(size)
    }
    return sizes.sort((a, b) => a - b)
  }

  setPageSizeSelector(size: number): void {
    if (this.model.pagination != null && this.model.page_size_options.length > 0) {
      this.tabulator.options.paginationSizeSelector = this.pageSizeSelector(size)
    }
  }

  setPageSize(): void {
    if (this.tabulator == null) {
      return
    }
    if (!this._updating_page_size) {
      this._automatic_page_size = this.model.page_size == null
    }
    if (this.model.pagination === "remote") {
      // The public setter also requests page 1, overriding the page clamped by Python.
      this.tabulator.modules.page.setPageSize(this.page_size)
      this.setRowCount()
      if (this.model.page_size == null) {
        this._request_resize_redraw()
      }
    } else if (this.model.pagination === "local") {
      this.tabulator.setPageSize(this.model.page_size)
      this.setStyles()
    }
  }

  setSelection(): void {
    if (this._selection_updating) {
      return
    }
    if (this.tabulator == null || this._initializing || !this.tabulator.initialized) {
      this._selection_pending = true
      return
    }
    this._selection_pending = false

    const indices = this.model.source.selected.indices
    const current_indices: any = this.tabulator.getSelectedData().map((row: any) => row._index)
    if (JSON.stringify(indices) == JSON.stringify(current_indices)) {
      return
    }
    this._selection_updating = true
    this.tabulator.deselectRow()
    this.tabulator.selectRow(indices)
    // Scroll once, to the last selected row that is displayed (e.g. on the current page).
    const displayed = new Set(this.tabulator.rowManager.getDisplayRows())
    for (let i = indices.length - 1; i >= 0; i--) {
      const row = this.tabulator.rowManager.findRow(indices[i])
      if (row && displayed.has(row)) {
        this.tabulator.scrollToRow(indices[i], "center", false).catch(() => {})
        break
      }
    }
    this._selection_updating = false
  }

  restore_scroll(horizontal: boolean=true, vertical: boolean=true): void {
    if (!(horizontal || vertical)) {
      return
    }
    this._pending_scroll_restores += 1
    const apply = (attempts: number) => {
      requestAnimationFrame(() => {
        const el = this.tabulator?.rowManager?.element
        if (el == null) {
          this._pending_scroll_restores -= 1
          return
        }
        // Read when applied, so a scroll the user made meanwhile is kept.
        const opts: ScrollToOptions = {behavior: "instant"}
        if (vertical) {
          opts.top = this._lastVerticalScrollbarTopPosition
        }
        if (horizontal) {
          opts.left = this._lastHorizontalScrollbarLeftPosition
        }
        this._updating_scroll = true
        el.scrollTo(opts)
        this._updating_scroll = false
        if (vertical) {
          this._restored_scroll.top = el.scrollTop
        }
        if (horizontal) {
          this._restored_scroll.left = el.scrollLeft
        }
        // Rows still rendering clamp the position; offsets are fractional when zoomed.
        const restored = (
          (opts.top == null || Math.abs(el.scrollTop - opts.top) < 1) &&
          (opts.left == null || Math.abs(el.scrollLeft - opts.left) < 1)
        )
        if (!restored && attempts > 0) {
          apply(attempts - 1)
          return
        }
        this._pending_scroll_restores -= 1
      })
    }
    apply(10)
  }

  // Update model

  record_scroll() {
    if (this._updating_scroll) {
      return
    }
    const {scrollTop, scrollLeft} = this.tabulator.rowManager.element
    // Scroll events arrive after _updating_scroll is cleared, so while restoring
    // ignore the reset to the start and the clamped position.
    const pending = this._pending_scroll_restores > 0
    const restored = this._restored_scroll
    if (!pending || (scrollTop !== 0 && scrollTop !== restored.top)) {
      this._lastVerticalScrollbarTopPosition = scrollTop
    }
    if (!pending || (scrollLeft !== 0 && scrollLeft !== restored.left)) {
      this._lastHorizontalScrollbarLeftPosition = scrollLeft
    }
  }

  rowClicked(e: any, row: any) {
    if (
      this._selection_updating ||
        this._initializing ||
        isString(this.model.select_mode) ||
        this.model.select_mode === false ||  // selection disabled
        this.model.configuration.dataTree || // dataTree does not support selection
        e.srcElement?.innerText === "►"      // expand button
    ) {
      return
    }
    let indices: number[] = []
    const selected = this.model.source.selected
    const index: number = row._row.data._index

    if (e.ctrlKey || e.metaKey) {
      indices = [...selected.indices]
    } else if (e.shiftKey && this._last_selected_row) {
      const rows = row._row.parent.getDisplayRows()
      const start_idx = rows.indexOf(this._last_selected_row)
      if (start_idx !== -1) {
        const end_idx = rows.indexOf(row._row)
        const reverse = start_idx > end_idx
        const [start, end] = reverse ? [end_idx+1, start_idx+1] : [start_idx, end_idx]
        indices = rows.slice(start, end).map((r: any) => r.data._index)
        if (reverse) { indices = indices.reverse() }
      }
    }
    const flush = !(e.ctrlKey || e.metaKey || e.shiftKey)
    const includes = indices.includes(index)
    const remote = this.model.pagination === "remote"

    // Toggle the index on or off (if remote we let Python do the toggling)
    if (!includes || remote) {
      indices.push(index)
    } else {
      indices.splice(indices.indexOf(index), 1)
    }
    // Remove the first selected indices when selectable is an int.
    if (isNumber(this.model.select_mode)) {
      while (indices.length > this.model.select_mode) {
        indices.shift()
      }
    }
    const filtered = this._filter_selected(indices)
    if (!remote) {
      this.tabulator.deselectRow()
      this.tabulator.selectRow(filtered)
    }
    this._last_selected_row = row._row
    this._selection_updating = true
    if (!remote) {
      selected.indices = filtered
    }
    this.model.trigger_event(new SelectionEvent(indices, !includes, flush))
    this._selection_updating = false
  }

  _filter_selected(indices: number[]): number[] {
    const selectable = this.model.selectable_rows
    if (selectable == null) {
      return [...indices]
    }
    const selectable_set = as_set(selectable)
    return indices.filter((ind) => selectable_set.has(ind))
  }

  rowSelectionChanged(data: any, _row: any, selected: any, deselected: any): void {
    if (
      this._selection_updating ||
        this._initializing ||
        isBoolean(this.model.select_mode) ||
        isNumber(this.model.select_mode) ||
        this.model.configuration.dataTree
    ) {
      return
    }
    if (this.model.pagination === "remote") {
      const selected_indices = selected.map((x: any) => x._row.data._index)
      const deselected_indices = deselected.map((x: any) => x._row.data._index)
      if (selected_indices.length > 0) {
        this._selection_updating = true
        this.model.trigger_event(new SelectionEvent(selected_indices, true, false))
      }
      if (deselected_indices.length > 0) {
        this._selection_updating = true
        this.model.trigger_event(new SelectionEvent(deselected_indices, false, false))
      }
    } else {
      const indices: number[] = data.map((row: any) => row._index)
      const filtered = this._filter_selected(indices)
      this._selection_updating = indices.length === filtered.length
      this.model.source.selected.indices = filtered
    }
    this._selection_updating = false
  }

  cellEdited(cell: any): void {
    const field = cell._cell.column.field
    const column_def = this.columns.get(field)
    const index = cell.getData()._index
    const value = cell._cell.value
    const key = `${field}:${index}`
    const column = this.model.source.get_column(field)
    const nullable = Array.isArray(column) || column instanceof Float64Array || column instanceof Float32Array
    if (nullable && (column_def.validator === "numeric" || column_def.validator === "integer") && value === "") {
      // setValue below re-triggers cellEdited recursively for the actual
      // (NaN) edit. By then cell._cell.oldValue has already been overwritten
      // with this now-discarded "" attempt, so the true pre-edit value is
      // stashed here and picked back up on that recursive call.
      this._pending_old_values.set(key, cell._cell.oldValue)
      cell.setValue(NaN, true)
      return
    }
    let old_value = cell._cell.oldValue
    if (this._pending_old_values.has(key)) {
      old_value = this._pending_old_values.get(key)
      this._pending_old_values.delete(key)
    }
    this.model.trigger_event(new TableEditEvent(field, index, value, old_value))
    this._tabulator_cell_updating = true
    comm_settings.debounce = false
    try {
      this.model.source.patch({[field]: [[index, value]]})
    } finally {
      comm_settings.debounce = true
      this._tabulator_cell_updating = false
    }
    this.refitColumns(field)
    this.tabulator.scrollToRow(index, "top", false)
    this._refreshTickCrossDisabled(cell.getRow())
  }

  _tickCrossRow(index: number): any {
    for (const row of this.tabulator.getRows()) {
      if (row.getData()._index === index) {
        return row
      }
    }
    return null
  }

  _refreshTickCrossDisabled(row: any = null): void {
    if (this.tabulator == null || this._tickCrossEditable.size === 0) {
      return
    }
    for (const [field, editable] of this._tickCrossEditable) {
      const column = this.tabulator.getColumn(field)
      if (column == null) {
        continue
      }
      const cells = row == null ? column.getCells() : row.getCells().filter((item: any) => item.getField() === field)
      for (const item of cells) {
        const element = item.getElement()
        if (element.classList.contains("tabulator-editing")) {
          if (!editable(item)) {
            item.cancelEdit()
          }
          continue
        }
        const input = element.querySelector("input[type='checkbox']") as HTMLInputElement | null
        if (input != null) {
          input.disabled = !editable(item)
        }
      }
    }
  }
}

export const TableLayout = Enum("fit_data", "fit_data_fill", "fit_data_stretch", "fit_data_table", "fit_columns")

export namespace TabulatorColumn {
  export type Attrs = p.AttrsOf<Props>
  export type Props = Model.Props & {
    field: p.Property<string>
    title: p.Property<string | null>
    width: p.Property<number>
    formatter: p.Property<any>
    editor: p.Property<any>
  }
}

export interface TabulatorColumn extends TabulatorColumn.Attrs {}

export class TabulatorColumn extends Model {
  declare properties: TabulatorColumn.Props

  constructor(attrs?: Partial<TabulatorColumn.Attrs>) {
    super(attrs)
  }

  static override __module__ = "panel.models.tabulator"

  static {
    this.define<TabulatorColumn.Props>(({Any, Float, Nullable, Str}) => ({
      field:     [ Str              ],
      title:     [ Nullable(Str), null ],
      width:     [ Float,          300 ],
      formatter: [ Nullable(Any), null ],
      editor:    [ Nullable(Any), null ],
    }))
  }
}

export namespace DataTabulator {
  export type Attrs = p.AttrsOf<Props>
  export type Props = HTMLBox.Props & {
    aggregators: p.Property<any>
    buttons: p.Property<any>
    children: p.Property<Map<number, LayoutDOM>>
    columns: p.Property<TabulatorColumn[]>
    configuration: p.Property<any>
    download: p.Property<boolean>
    editable: p.Property<boolean>
    embed_content: p.Property<boolean>
    expanded: p.Property<number[]>
    filename: p.Property<string>
    filters: p.Property<any[]>
    follow: p.Property<boolean>
    frozen_rows: p.Property<number[]>
    groupby: p.Property<string[]>
    hidden_columns: p.Property<string[]>
    indexes: p.Property<string[]>
    initial_page_size: p.Property<number>
    layout: p.Property<typeof TableLayout["__type__"]>
    max_page: p.Property<number>
    movable_columns: p.Property<boolean>
    page: p.Property<number>
    page_size: p.Property<number | null>
    page_size_options: p.Property<number[]>
    pagination: p.Property<string | null>
    placeholder: p.Property<string | null>
    row_count: p.Property<number>
    select_mode: p.Property<any>
    selectable_rows: p.Property<number[] | null>
    source: p.Property<ColumnDataSource>
    sorters: p.Property<any[]>
    cell_styles: p.Property<any>
    theme_classes: p.Property<string[]>
    container_popup: p.Property<boolean>
  }
}

export interface DataTabulator extends DataTabulator.Attrs { }

// The Bokeh .ts model corresponding to the Bokeh .py model
export class DataTabulator extends HTMLBox {
  declare properties: DataTabulator.Props

  constructor(attrs?: Partial<DataTabulator.Attrs>) {
    super(attrs)
  }

  static override __module__ = "panel.models.tabulator"

  static {
    this.prototype.default_view = DataTabulatorView

    this.define<DataTabulator.Props>(({Any, List, Bool, Nullable, Float, Ref, Str}) => ({
      aggregators:    [ Any,                     {} ],
      buttons:        [ Any,                     {} ],
      children:       [ Any,              new Map() ],
      configuration:  [ Any,                     {} ],
      columns:        [ List(Ref(TabulatorColumn)), [] ],
      download:       [ Bool,              false ],
      editable:       [ Bool,               true ],
      embed_content:  [ Bool,               false ],
      expanded:       [ List(Float),           [] ],
      filename:       [ Str,         "table.csv" ],
      filters:        [ List(Any),              [] ],
      follow:         [ Bool,               true ],
      frozen_rows:    [ List(Float),           [] ],
      groupby:        [ List(Str),           [] ],
      hidden_columns: [ List(Str),           [] ],
      indexes:        [ List(Str),           [] ],
      initial_page_size: [ Float,             20 ],
      layout:         [ TableLayout,     "fit_data" ],
      max_page:       [ Float,                   0 ],
      movable_columns: [ Bool,               false ],
      pagination:     [ Nullable(Str),      null ],
      page:           [ Float,                   0 ],
      page_size:      [ Nullable(Float),       null ],
      page_size_options: [ List(Float),        [] ],
      placeholder:    [ Nullable(Str),      null ],
      row_count:      [ Float,                   0 ],
      select_mode:    [ Any,                   true ],
      selectable_rows: [ Nullable(List(Float)), null ],
      source:         [ Ref(ColumnDataSource)       ],
      sorters:        [ List(Any),              [] ],
      cell_styles:    [ Any,                     {} ],
      theme_classes:  [ List(Str),           [] ],
      container_popup: [ Bool, true ],
    }))
  }
}
