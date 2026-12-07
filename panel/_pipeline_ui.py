"""
Frontend components of the Pipeline: the stepper (with its "All
routes" lanes view and phone layout), the route choice cards and the
error alert.

They are styled only with the theme variables that both the classic
Panel themes and Panel Material UI define, so they follow the
surrounding design in light and dark mode.
"""
from __future__ import annotations

import typing as t

import param

from .custom import JSComponent

_CSS = """
:host {
  display: block;
  font-family: inherit;
  color: var(--panel-on-background-color, inherit);
  --ps-primary: var(--panel-primary-color, #1976d2);
  --ps-on-primary: var(--panel-on-primary-color, #fff);
  --ps-surface: var(--panel-surface-color, #fff);
  --ps-on-surface: var(--panel-on-surface-color, var(--panel-on-background-color, #000));
  --ps-line: var(--divider-color, var(--border-color, var(--panel-border-color, rgba(128, 128, 128, 0.4))));
  --ps-outline: var(--border-color, var(--panel-border-color, rgba(128, 128, 128, 0.5)));
  --ps-danger: var(--danger-bg-color, #d32f2f);
  --ps-muted: color-mix(in srgb, var(--panel-on-background-color, #000) 62%, transparent);
  --ps-faint: color-mix(in srgb, var(--panel-on-background-color, #000) 40%, transparent);
  --ps-disabled: color-mix(in srgb, var(--panel-on-background-color, #000) 14%, transparent);
}
*, *::before, *::after { box-sizing: border-box; }
button {
  font: inherit; color: inherit; background: none; border: 0; margin: 0;
  padding: 0; cursor: pointer; text-align: left;
}
button:disabled { cursor: default; }
button:focus-visible, .choice:focus-within {
  outline: 2px solid var(--ps-primary); outline-offset: 2px;
}
svg { display: block; fill: currentColor; }

.ps-steps {
  display: flex; align-items: center; padding: 8px 4px 16px; overflow-x: auto;
}
.step {
  display: flex; align-items: center; gap: 8px; flex: none;
  padding: 2px 4px 2px 0; border-radius: 4px;
}
.step:not(:disabled):not(.s-active):hover {
  background: color-mix(in srgb, var(--ps-primary) 8%, transparent);
}
.lbl { font-size: 14px; line-height: 1.25; color: var(--ps-muted); }
.lbl small { display: block; font-size: 12px; }
.step.s-completed .lbl, .step.s-active .lbl {
  color: var(--panel-on-background-color, inherit); font-weight: 500;
}
.step.s-error .lbl, .step.s-error .lbl small { color: var(--ps-danger); }
.step.s-disabled .lbl { color: var(--ps-faint); }
.forkb {
  display: inline-flex; align-items: center; gap: 4px; font-size: 12px;
  color: var(--ps-muted); font-weight: 400;
}
.forkb svg { width: 14px; height: 14px; }

.icon {
  width: 24px; height: 24px; border-radius: 50%; flex: none;
  display: inline-flex; align-items: center; justify-content: center;
  font-size: 12px; font-weight: 500; line-height: 1;
  background: var(--ps-faint); color: var(--panel-background-color, #fff);
}
.icon svg { width: 16px; height: 16px; }
.s-completed > .icon, .s-active > .icon { background: var(--ps-primary); color: var(--ps-on-primary); }
.s-upcoming.up-next > .icon {
  background: transparent; color: var(--ps-primary); border: 2px solid var(--ps-primary);
}
.s-disabled > .icon { background: var(--ps-disabled); color: var(--ps-faint); }
.s-error > .icon { background: var(--ps-danger); color: #fff; font-size: 14px; font-weight: 700; }

.conn { flex: 1; height: 1px; min-width: 24px; margin: 0 8px; background: var(--ps-line); }
.conn.done { height: 2px; background: var(--ps-primary); }

.all {
  flex: none; margin-left: 16px; display: inline-flex; align-items: center; gap: 6px;
  padding: 4px 8px; border-radius: 4px; font-size: 13px; font-weight: 500;
  color: var(--ps-primary);
}
.all:hover { background: color-mix(in srgb, var(--ps-primary) 8%, transparent); }
.all svg { width: 16px; height: 16px; }

.mhead { display: none; padding-bottom: 12px; }
.mhead .row { display: flex; align-items: baseline; gap: 8px; justify-content: space-between; }
.mhead .over {
  font-size: 12px; letter-spacing: 0.08em; text-transform: uppercase; color: var(--ps-muted);
}
.mhead .cap { font-size: 12px; color: var(--ps-muted); }
.mhead .cap.warn { color: var(--ps-danger); }
.mhead h2 { margin: 2px 0 10px; font-size: 24px; font-weight: 500; line-height: 1.3; }
.bar {
  height: 4px; border-radius: 2px; overflow: hidden; position: relative;
  background: color-mix(in srgb, var(--ps-primary) 24%, transparent);
}
.bar > div { position: absolute; inset: 0 auto 0 0; background: var(--ps-primary); border-radius: 2px; }

.dots { display: none; align-items: center; justify-content: center; gap: 8px; min-height: 36px; }
.dots span { width: 8px; height: 8px; border-radius: 50%; background: var(--ps-disabled); }
.dots span.done { background: color-mix(in srgb, var(--ps-primary) 50%, transparent); }
.dots span.on { background: var(--ps-primary); }
.dots span.err { background: var(--ps-danger); }

@media (max-width: 600px) {
  .ps-steps { display: none; }
  .mhead { display: block; }
  .dots { display: flex; }
}

dialog {
  background: var(--ps-surface); color: var(--ps-on-surface); font-family: inherit;
  border: 1px solid var(--ps-line); border-radius: 8px; padding: 16px 20px;
  max-width: 92vw; max-height: 90vh; box-shadow: 0 8px 32px rgba(0, 0, 0, 0.3);
}
dialog::backdrop { background: rgba(0, 0, 0, 0.4); }
.dhead { display: flex; align-items: center; justify-content: space-between; gap: 24px; margin-bottom: 12px; }
.dhead h3 { margin: 0; font-size: 16px; font-weight: 500; }
.close { border-radius: 4px; padding: 4px 8px; font-size: 13px; color: var(--ps-primary); }
.lanes-scroll { overflow: auto; max-width: 100%; }
.lanes { position: relative; }
.lanes svg.edges { position: absolute; inset: 0; overflow: visible; pointer-events: none; }
.edges path { fill: none; stroke: var(--ps-outline); stroke-width: 1.5; }
.edges .arrow { fill: var(--ps-outline); stroke: none; }
.edges .cap { stroke: var(--ps-outline); stroke-width: 1.5; }
.edges .e-taken { stroke: var(--ps-primary); stroke-width: 2; }
.edges .e-ahead { stroke: color-mix(in srgb, var(--ps-primary) 55%, transparent); stroke-width: 2; }
.edges .e-dead { stroke-dasharray: 4 3; }
.edges polygon.e-taken { fill: var(--ps-primary); }
.edges polygon.e-ahead { fill: color-mix(in srgb, var(--ps-primary) 55%, transparent); }
.node {
  position: absolute; height: 32px; display: flex; align-items: center; gap: 6px;
  padding: 0 12px 0 4px; border-radius: 16px; border: 1px solid var(--ps-outline);
  background: var(--ps-surface); font-size: 13px; color: var(--ps-muted);
}
.node .lbl { font-size: 13px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.node .icon { width: 22px; height: 22px; }
.node.s-completed { border-color: var(--ps-primary); }
.node.s-completed .lbl { color: var(--ps-on-surface); }
.node.s-active {
  border: 2px solid var(--ps-primary); color: var(--ps-on-surface);
  background: color-mix(in srgb, var(--ps-primary) 12%, var(--ps-surface));
}
.node.s-active .lbl { color: var(--ps-on-surface); font-weight: 500; }
.node.s-upcoming { border-color: color-mix(in srgb, var(--ps-primary) 55%, transparent); }
.node.s-error { border-color: var(--ps-danger); }
.node.dead { border-style: dashed; }
.node:not(:disabled):hover { background: color-mix(in srgb, var(--ps-primary) 10%, var(--ps-surface)); }
.node:disabled .lbl { color: var(--ps-faint); }

.choices-head {
  margin-top: 24px; font-size: 12px; letter-spacing: 0.08em; text-transform: uppercase;
  color: var(--ps-muted); margin-bottom: 8px;
}
.choices { display: grid; grid-template-columns: repeat(auto-fill, minmax(240px, 1fr)); gap: 12px; max-width: 840px; }
.choice {
  position: relative; display: flex; gap: 12px; align-items: center; cursor: pointer;
  border: 1px solid var(--ps-line); border-radius: 8px; padding: 12px 14px;
}
.choice.sel {
  border: 2px solid var(--ps-primary); padding: 11px 13px;
  background: color-mix(in srgb, var(--ps-primary) 7%, transparent);
}
.choice input { position: absolute; opacity: 0; inset: 0; margin: 0; cursor: pointer; }
.radio {
  width: 20px; height: 20px; border-radius: 50%; flex: none;
  border: 2px solid var(--ps-muted); position: relative;
}
.sel .radio { border-color: var(--ps-primary); }
.sel .radio::after {
  content: ""; position: absolute; inset: 3px; border-radius: 50%; background: var(--ps-primary);
}
.choice b { font-weight: 500; display: block; }
.choice small { color: var(--ps-muted); font-size: 13px; }

.alert {
  display: flex; gap: 12px; align-items: flex-start; padding: 10px 16px;
  border-radius: 6px; border: 1px solid color-mix(in srgb, var(--ps-danger) 45%, transparent);
  background: color-mix(in srgb, var(--ps-danger) 12%, var(--ps-surface));
  color: var(--ps-on-surface);
}
.alert .ai { color: var(--ps-danger); width: 22px; height: 22px; flex: none; margin-top: 1px; }
.alert .msg { flex: 1; min-width: 0; font-size: 14px; line-height: 1.5; padding-top: 1px; }
.alert .msg span { display: block; color: var(--ps-muted); font-size: 13px; }
.alert .act {
  flex: none; font-size: 13px; font-weight: 500; padding: 2px 8px; border-radius: 4px;
  color: var(--ps-danger);
}
.alert pre {
  margin: 8px 0 0; padding: 8px 10px; border-radius: 4px; overflow: auto; max-height: 240px;
  font-size: 12px; white-space: pre-wrap; word-break: break-word;
  background: color-mix(in srgb, var(--ps-on-surface) 6%, transparent);
}
"""

_ICONS = """
const SVGNS = "http://www.w3.org/2000/svg"
const PATHS = {
  check: "M9 16.2 4.8 12l-1.4 1.4L9 19 21 7l-1.4-1.4z",
  fork: "M14 4l2.29 2.29-2.88 2.88 1.42 1.42 2.88-2.88L20 10V4zm-4 0H4v6l2.29-2.29 4.71 4.7V20h2v-8.41l-5.29-5.3z",
  error: "M12 2a10 10 0 100 20 10 10 0 000-20zm1 15h-2v-2h2zm0-4h-2V7h2z",
}
function icon(name, size) {
  const svg = document.createElementNS(SVGNS, "svg")
  svg.setAttribute("viewBox", "0 0 24 24")
  svg.setAttribute("aria-hidden", "true")
  const path = document.createElementNS(SVGNS, "path")
  path.setAttribute("d", PATHS[name])
  svg.appendChild(path)
  return svg
}
function el(tag, cls, text) {
  const node = document.createElement(tag)
  if (cls) { node.className = cls }
  if (text != null) { node.textContent = text }
  return node
}
function stepIcon(state, label) {
  const span = el("span", "icon")
  if (state === "completed") { span.appendChild(icon("check")) }
  else if (state === "error") { span.textContent = "!" }
  else { span.textContent = label }
  return span
}
"""

_STEPPER_ESM = _ICONS + r"""
export function render({ model }) {
  const root = el("div", "ps")
  const dialog = document.createElement("dialog")
  let dialogBody = null

  function pick(stage) {
    if (dialog.open) { dialog.close() }
    model.send_msg({stage})
  }

  function stepButton(step, index) {
    const cls = ["step", `s-${step.state}`]
    if (step.next) { cls.push("up-next") }
    const btn = el("button", cls.join(" "))
    btn.type = "button"
    btn.disabled = !step.clickable && step.state !== "active"
    if (step.state === "active") { btn.setAttribute("aria-current", "step"); btn.tabIndex = -1 }
    btn.dataset.stage = step.name
    btn.appendChild(stepIcon(step.state, String(index + 1)))
    const lbl = el("span", "lbl", step.name)
    if (step.caption) { lbl.appendChild(el("small", null, step.caption)) }
    if (step.routes > 1) {
      const badge = el("span", "forkb")
      badge.appendChild(icon("fork"))
      badge.appendChild(document.createTextNode(`${step.routes} routes`))
      lbl.appendChild(badge)
    }
    btn.appendChild(lbl)
    if (step.clickable) { btn.addEventListener("click", () => pick(step.name)) }
    return btn
  }

  function lanesView(data) {
    const NODE_H = 32, ROW = 52, GUT = 44, PAD = 8
    const colW = {}
    for (const n of data.nodes) {
      colW[n.col] = Math.max(colW[n.col] || 0, Math.min(240, 58 + 7 * n.name.length))
    }
    const x = {}
    let cx = PAD
    for (const c of Object.keys(colW).map(Number).sort((a, b) => a - b)) {
      x[c] = cx
      cx += colW[c] + GUT
    }
    const width = cx - GUT + PAD + 16
    const height = (data.n_lanes - 1) * ROW + NODE_H + 2 * PAD
    const box = el("div", "lanes")
    box.style.width = `${width}px`
    box.style.height = `${height}px`

    const byName = {}
    const firstCol = {}
    for (const n of data.nodes) {
      byName[n.name] = n
      firstCol[n.lane] = Math.min(firstCol[n.lane] ?? Infinity, n.col)
    }
    const top = n => PAD + n.lane * ROW
    const mid = n => top(n) + NODE_H / 2

    const svg = document.createElementNS(SVGNS, "svg")
    svg.setAttribute("class", "edges")
    svg.setAttribute("width", width)
    svg.setAttribute("height", height)
    const order = {other: 0, dead: 0, ahead: 1, taken: 2}
    const edges = [...data.edges].sort((a, b) => order[a.kind] - order[b.kind])
    const mk = (tag, attrs) => {
      const node = document.createElementNS(SVGNS, tag)
      for (const [k, v] of Object.entries(attrs)) { node.setAttribute(k, v) }
      return node
    }
    for (const e of edges) {
      const s = byName[e.src], d = byName[e.dst]
      const sx = x[s.col] + colW[s.col], sy = mid(s)
      const dx = x[d.col], dy = mid(d)
      let path = `M${sx},${sy}`
      if (s.lane === d.lane) { path += ` H${dx}` }
      else {
        const vx = d.col === firstCol[d.lane] ? sx + GUT / 2 : dx - GUT / 2
        path += ` H${vx} V${dy} H${dx}`
      }
      const cls = `e-${e.kind}`
      svg.appendChild(mk("path", {d: path, class: cls}))
      svg.appendChild(mk("polygon", {
        points: `${dx},${dy} ${dx - 7},${dy - 4} ${dx - 7},${dy + 4}`, class: `arrow ${cls}`,
      }))
    }
    for (const n of data.nodes) {
      if (!n.end) { continue }
      const ex = x[n.col] + colW[n.col] + 8
      svg.appendChild(mk("line", {x1: ex, x2: ex, y1: mid(n) - 8, y2: mid(n) + 8, class: "cap"}))
    }
    box.appendChild(svg)

    for (const n of data.nodes) {
      const cls = ["node", `s-${n.state}`]
      if (n.dead) { cls.push("dead") }
      const btn = el("button", cls.join(" "))
      btn.type = "button"
      btn.dataset.stage = n.name
      btn.title = n.end ? `${n.name} (ends here)` : n.name
      btn.disabled = !n.clickable && n.state !== "active"
      btn.style.left = `${x[n.col]}px`
      btn.style.top = `${top(n)}px`
      btn.style.width = `${colW[n.col]}px`
      const ic = stepIcon(n.state, String(n.col + 1))
      btn.appendChild(ic)
      btn.appendChild(el("span", "lbl", n.name))
      if (n.clickable) { btn.addEventListener("click", () => pick(n.name)) }
      box.appendChild(btn)
    }
    const scroll = el("div", "lanes-scroll")
    scroll.appendChild(box)
    return scroll
  }

  function buildDialog() {
    dialog.replaceChildren()
    const head = el("div", "dhead")
    head.appendChild(el("h3", null, "All routes"))
    const close = el("button", "close", "Close")
    close.type = "button"
    close.addEventListener("click", () => dialog.close())
    head.appendChild(close)
    dialog.appendChild(head)
    dialogBody = lanesView(model.lanes)
    dialog.appendChild(dialogBody)
  }

  function build() {
    const steps = model.steps || []
    root.replaceChildren()
    if (model.mode === "dots") {
      const dots = el("div", "dots")
      for (const s of steps) {
        const cls = s.state === "active" ? "on" : s.state === "completed" ? "done" : s.state === "error" ? "err" : ""
        dots.appendChild(el("span", cls))
      }
      root.appendChild(dots)
      return
    }
    const idx = Math.max(0, steps.findIndex(s => s.state === "active"))
    const active = steps[idx]

    const mhead = el("div", "mhead")
    const row = el("div", "row")
    row.appendChild(el("span", "over", `Step ${idx + 1} of ${steps.length}`))
    const cap = el("span", model.warn ? "cap warn" : "cap", model.caption)
    row.appendChild(cap)
    mhead.appendChild(row)
    mhead.appendChild(el("h2", null, active ? active.name : ""))
    const bar = el("div", "bar")
    const fill = el("div")
    fill.style.width = `${steps.length ? 100 * (idx + 0.5) / steps.length : 0}%`
    bar.appendChild(fill)
    mhead.appendChild(bar)
    root.appendChild(mhead)

    const wrap = el("div", "ps-steps")
    steps.forEach((step, i) => {
      if (i) {
        wrap.appendChild(el("div", step.state === "completed" || step.state === "active" ? "conn done" : "conn"))
      }
      wrap.appendChild(stepButton(step, i))
    })
    const lanes = model.lanes
    if (lanes && lanes.n_lanes > 1) {
      const all = el("button", "all")
      all.type = "button"
      all.appendChild(icon("fork"))
      all.appendChild(document.createTextNode("All routes"))
      all.addEventListener("click", () => { buildDialog(); dialog.showModal() })
      wrap.appendChild(all)
    }
    root.appendChild(wrap)
    root.appendChild(dialog)
    if (dialog.open) { buildDialog() }
  }

  model.on("steps", build)
  model.on("lanes", build)
  model.on("caption", build)
  model.on("warn", build)
  build()
  return root
}
"""

_ROUTES_ESM = _ICONS + r"""
export function render({ model }) {
  const root = el("div", "ps")
  const group = `route-${Math.random().toString(36).slice(2)}`

  function build() {
    root.replaceChildren()
    if (model.options.length < 2) { return }
    root.appendChild(el("div", "choices-head", model.heading))
    const grid = el("div", "choices")
    grid.setAttribute("role", "radiogroup")
    for (const opt of model.options) {
      const label = el("label", opt.value === model.value ? "choice sel" : "choice")
      const input = document.createElement("input")
      input.type = "radio"
      input.name = group
      input.value = opt.value
      input.checked = opt.value === model.value
      input.addEventListener("change", () => { model.value = opt.value })
      label.appendChild(input)
      label.appendChild(el("span", "radio"))
      const text = el("div")
      text.appendChild(el("b", null, opt.label))
      label.appendChild(text)
      grid.appendChild(label)
    }
    root.appendChild(grid)
  }
  model.on("options", build)
  model.on("value", build)
  build()
  return root
}
"""

_ALERT_ESM = _ICONS + r"""
export function render({ model }) {
  const root = el("div", "ps")
  let open = false

  function build() {
    root.replaceChildren()
    const alert = el("div", "alert")
    alert.setAttribute("role", "alert")
    const ic = icon("error")
    ic.setAttribute("class", "ai")
    alert.appendChild(ic)
    const msg = el("div", "msg", model.title)
    if (model.message) { msg.appendChild(el("span", null, model.message)) }
    if (open) { msg.appendChild(el("pre", null, model.details)) }
    alert.appendChild(msg)
    const btn = el("button", "act", open ? "Hide details" : "Details")
    btn.type = "button"
    btn.setAttribute("aria-expanded", String(open))
    btn.addEventListener("click", () => { open = !open; build() })
    alert.appendChild(btn)
    root.appendChild(alert)
  }
  model.on("title", build)
  model.on("message", build)
  model.on("details", build)
  build()
  return root
}
"""


class _PipelineComponent(JSComponent):

    __abstract = True

    def __init__(self, **params):
        params.setdefault('stylesheets', [_CSS])
        params.setdefault('sizing_mode', 'stretch_width')
        super().__init__(**params)


class PipelineStepper(_PipelineComponent):
    """
    A horizontal stepper of the route through a Pipeline, with a
    secondary view of every route as lanes and a compact phone layout.

    The `steps` are dictionaries with `name`, `state` (one of
    'completed', 'active', 'error', 'upcoming' or 'disabled'),
    `caption`, `routes` (the number of next stages, shown as a marker
    when more than one), `next` and `clickable`. The `lanes`
    describe the whole graph.
    """

    steps = param.List(default=[])

    lanes = param.Dict(default={})

    caption = param.String(default='', doc="""
        Text shown opposite the step counter on phones.""")

    warn = param.Boolean(default=False, doc="""
        Whether the caption is shown as a warning.""")

    mode = param.Selector(default='stepper', objects=['stepper', 'dots'], doc="""
        Whether to render the stepper or only the step dots that are
        shown between Back and Next on phones.""")  # type: ignore[var-annotated]

    _esm = _STEPPER_ESM

    def __init__(self, **params):
        self._select_callback: t.Callable[[str], t.Any] | None = None
        super().__init__(**params)

    def on_select(self, callback: t.Callable[[str], t.Any]):
        self._select_callback = callback

    def _handle_msg(self, data: t.Any) -> None:
        stage = data.get('stage') if isinstance(data, dict) else None
        if stage is not None and self._select_callback:
            self._select_callback(stage)


class PipelineRoutes(_PipelineComponent):
    """
    Radio cards to choose between the routes ahead at a fork.
    """

    options = param.List(default=[], doc="""
        Dictionaries with the `value` and the `label` of each route.""")

    value = param.String(default=None, allow_None=True)

    heading = param.String(default='Choose a route')

    _esm = _ROUTES_ESM


class PipelineAlert(_PipelineComponent):
    """
    An inline alert for a stage that failed, with the traceback
    available through a Details action.
    """

    title = param.String(default='')

    message = param.String(default='')

    details = param.String(default='')

    _esm = _ALERT_ESM
