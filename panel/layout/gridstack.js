import {GridStack} from "gridstack"

export function render({model, el, view}) {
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
    margin: 0, mode: "float",
  }, container)

  function layout() {
    grid.cellHeight(cellHeight())
    view.schedule_layout()
  }

  let nodes = new Map()
  function load() {
    grid.load(model.state.map(({id, x0, y0, x1, y1}) => ({id, x: x0, y: y0, w: x1-x0, h: y1-y0})))
    nodes = new Map(grid.engine.nodes.map(node => [node.id, node]))
    layout()
  }

  function mount() {
    load()
    const children = model.get_child("_items")
    model.state.forEach(({id}, i) => {
      const content = nodes.get(id).el.querySelector(".grid-stack-item-content")
      if (content.firstChild !== children[i]) content.replaceChildren(children[i])
    })
  }

  function update() {
    // New views aren't ready until the child callback. Local drags already moved their nodes.
    if (model.state.length !== nodes.size || model.state.some(({id}) => !nodes.has(id))) return
    const moved = model.state.some(({id, x0, y0, x1, y1}) => {
      const {x, y, w, h} = nodes.get(id)
      return x !== x0 || y !== y0 || x+w !== x1 || y+h !== y1
    })
    if (moved) load()
  }

  function sync() {
    model.state = model.state.map(({id}) => {
      const {x, y, w, h} = nodes.get(id)
      return {id, x0: x, y0: y, x1: x+w, y1: y+h}
    })
    layout()
  }

  mount()
  grid.on("dragstop resizestop", sync)
  model.on("_items", mount)
  model.on("state", update)
  model.on("allow_drag", () => grid.enableMove(model.allow_drag))
  model.on("allow_resize", () => grid.enableResize(model.allow_resize))
  model.on(["ncols", "nrows"], () => {
    grid.updateOptions({column: model.ncols || 1, row: model.nrows || 1})
    update()
    layout()
  })
  const observer = new ResizeObserver(layout)
  observer.observe(el)
  model.on("remove", () => {
    observer.disconnect()
    grid.destroy(false)
  })
}
