import { Terminal } from "@xterm/xterm"
import { FitAddon } from "@xterm/addon-fit"
import { WebLinksAddon } from "@xterm/addon-web-links"

function needsClear(model) {
  // A queued output patch can already include this clear or a later one.
  return model._clears > model._output[1]
}

// Maintain the transcript once per model, even while no view is mounted.
export function initialize({model}) {
  const data = model.data
  function update() {
    const [, , replace, chunk] = data._output
    const history = replace ? chunk : data.history + chunk
    // Legacy callbacks read the last write from output, even for repeated text.
    data.setv({history, output: chunk}, {sync: false, check_eq: false})
  }
  function clear() {
    if (needsClear(data)) {
      data.setv({history: "", output: ""}, {sync: false, check_eq: false})
    }
  }
  if (!data._output[0]) data.setv({output: data.history}, {sync: false})
  else if (!data._ready) update()
  data.properties._output.change.connect(update)
  data.properties._clears.change.connect(clear)
  data._ready = true
  return () => {
    data.properties._output.change.disconnect(update)
    data.properties._clears.change.disconnect(clear)
  }
}

export function render({model, host, view}) {
  // Panel can rerender an existing view without calling its remove hooks.
  view.disposeTerminal?.()
  const style = document.createElement("style")
  style.textContent =
    ":host([data-visible]) {display:grid;grid-template:minmax(0,1fr)/minmax(0,1fr)}" +
    ":host([data-fit-height]) {max-height:100%;max-height:stretch}" +
    ".terminal-container {width:100%;height:100%;overflow:hidden}" +
    ".terminal-container .xterm {box-sizing:border-box;height:100%;overflow:hidden;" +
    "border:1px solid var(--mui-palette-divider);border-radius:var(--mui-shape-borderRadius)}"
  const container = document.createElement("div")
  container.className = "terminal-container"
  // Unlike width, fit-content height does not shrink to the available space.
  function updateLayout() {
    host.host_el.toggleAttribute("data-visible", model.visible)
    host.host_el.toggleAttribute("data-fit-height", model.height_policy === "fit" && model.max_height == null)
  }
  updateLayout()
  model.on(["visible", "height_policy", "max_height"], updateLayout)
  host.content_el.append(style, container)

  const term = view.term = new Terminal(model.options)
  const fit = new FitAddon()
  term.loadAddon(fit)
  term.loadAddon(new WebLinksAddon())
  term.open(container)
  term.onData(key => model.send_msg({key}))

  const {cols, rows} = term
  let intrinsicWidth, intrinsicHeight
  function resize() {
    if (!container.clientWidth || !container.clientHeight) return
    if (!intrinsicWidth || !intrinsicHeight) {
      const screen = container.querySelector(".xterm-screen")
      intrinsicWidth = screen.offsetWidth
      intrinsicHeight = screen.offsetHeight
      if (!intrinsicWidth || !intrinsicHeight) return
      // Keep the original grid's intrinsic size. Otherwise fitting the scrollbar
      // shrinks an auto-sized parent on every ResizeObserver notification.
      container.style.containIntrinsicSize = `${intrinsicWidth}px ${intrinsicHeight}px`
      container.style.contain = "size"
    }
    const size = fit.proposeDimensions()
    if (size) {
      const fitWidth = model.width != null || container.clientWidth !== intrinsicWidth
      const fitHeight = model.height != null || container.clientHeight !== intrinsicHeight
      term.resize(fitWidth ? size.cols : cols, fitHeight ? size.rows : rows)
    }
    model.ncols = term.cols
    model.nrows = term.rows
  }
  const observer = new ResizeObserver(resize)
  observer.observe(container)
  model.on("after_render", resize)

  function write(text) {
    if (text) term.write(text.replace(/\r?\n/g, "\r\n"))
  }
  write(model.history)
  let sequence = model._output[0]
  model.on("_clears", () => {
    if (needsClear(model)) term.write("\x1bc")
  })
  model.on("output", () => {
    const [seq, , replace] = model._output
    // Queue resets behind pending writes, but not for direct JS writes.
    if (seq !== sequence && replace) term.write("\x1bc")
    sequence = seq
    write(model.output)
  })
  view.disposeTerminal = () => {
    observer.disconnect()
    term.dispose()
    delete view.term
    delete view.disposeTerminal
  }
  model.on("remove", view.disposeTerminal)
}
