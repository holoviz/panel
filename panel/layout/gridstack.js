import {GridStack} from "gridstack"

export function render({model, host, view}) {
  const el = host.content_el
  const container = document.createElement("div")
  // GridStack writes its own height. Measure the Panel container instead.
  el.classList.remove("grid-stack")
  container.className = "grid-stack"
  el.append(container)

  function cellHeight() {
    const stretch = ["stretch_height", "stretch_both", "scale_height", "scale_both"].includes(model.sizing_mode)
    const height = stretch ? el.clientHeight : model.height || model.min_height
    return height && model.nrows ? height / model.nrows : 80
  }

  const grid = GridStack.init({
    column: model.ncols || 1, row: model.nrows || 1, cellHeight: cellHeight(),
    disableResize: !model.allow_resize, disableDrag: !model.allow_drag,
    // GridStack's default drag guard can't see controls inside shadow roots.
    draggable: {
      cancel: 'input,textarea,button,select,option,[contenteditable="true"],[role="slider"],[role="combobox"],.MuiSlider-root',
    },
    margin: 0, mode: "float",
  }, container)

  function layout() {
    grid.cellHeight(cellHeight())
    view.schedule_layout()
  }

  let stateAtStart = null
  let nodes = new Map()
  let children = new Map()
  function mount() {
    const items = host.render_children("_items")
    children = new Map(model._item_ids.map((id, i) => [id, items[i]]))
    // ReactiveESM renders attached children after this callback.
    update(false)
  }

  function update(renderChildren = true) {
    // During a drag or resize GridStack replaces the cell with a placeholder.
    if (stateAtStart) return
    // The positions and child views can arrive in either order.
    if (model.state.length !== children.size || model.state.some(({id}) => !children.get(id))) return
    const changed = model.state.length !== nodes.size || model.state.some(({id, x0, y0, x1, y1}) => {
      if (!nodes.has(id)) return true
      const {x, y, w, h} = nodes.get(id)
      return x !== x0 || y !== y0 || x+w !== x1 || y+h !== y1
    })
    if (changed) {
      load()
      if (renderChildren) view.render_children()
    }
    layout()
  }

  function load() {
    grid.load(model.state.map(({id, x0, y0, x1, y1}) => ({id, x: x0, y: y0, w: x1-x0, h: y1-y0})))
    nodes = new Map(grid.engine.nodes.map(node => [node.id, node]))
    for (const [id, node] of nodes) {
      const content = node.el.querySelector(".grid-stack-item-content")
      const child = children.get(id)
      if (content && content.firstChild !== child) content.replaceChildren(child)
    }
  }

  function sync() {
    const stale = stateAtStart !== model.state
    stateAtStart = null
    if (stale || model.state.length !== nodes.size || model.state.some(({id}) => !nodes.has(id))) {
      update()
      return
    }
    model.state = model.state.map(({id}) => {
      const {x, y, w, h} = nodes.get(id)
      return {id, x0: x, y0: y, x1: x+w, y1: y+h}
    })
  }

  mount()
  grid.on("dragstart resizestart", () => { stateAtStart = model.state })
  grid.on("dragstop resizestop", sync)
  model.on("_items", mount)
  model.on("state", () => update())
  model.on(["height", "min_height", "sizing_mode"], layout)
  model.on("allow_drag", () => grid.enableMove(model.allow_drag))
  model.on("allow_resize", () => grid.enableResize(model.allow_resize))
  model.on("ncols", () => {
    grid.column(model.ncols || 1, "none")
    update()
  })
  model.on("nrows", () => {
    grid.updateOptions({row: model.nrows || 1})
    update()
  })
  const observer = new ResizeObserver(layout)
  observer.observe(el)
  model.on("remove", () => {
    observer.disconnect()
    grid.destroy(false)
  })
}
