export function render({model, el}) {
  const container = document.createElement("div")
  container.className = "swipe-container"
  el.append(container)

  function layer() {
    const outer = document.createElement("div")
    const inner = document.createElement("div")
    outer.className = "outer"
    inner.className = "inner"
    outer.append(inner)
    container.append(outer)
    return outer
  }

  const before = layer()
  const after = layer()
  const slider = document.createElement("div")
  slider.className = "slider"
  slider.tabIndex = 0
  slider.setAttribute("role", "slider")
  slider.setAttribute("aria-label", "Swipe")
  container.append(slider)

  function mount() {
    const children = model.get_child("objects")
    for (const [i, layer] of [before, after].entries()) {
      const inner = layer.firstChild
      const child = children[i]
      if (child == null) inner.replaceChildren()
      else if (child !== inner.firstChild) inner.replaceChildren(child)
    }
  }

  function update() {
    const {value, slider_width} = model
    const split = value === 0 || value === 100 ? `${value}%` : `calc(${value}% + 5px)`
    before.style.clipPath = `polygon(0% 0%, ${split} 0%, ${split} 100%, 0% 100%)`
    after.style.clipPath = `polygon(${split} 0%, 100% 0%, 100% 100%, ${split} 100%)`
    slider.style.left = `clamp(0px, ${split} - ${Math.floor(slider_width/2)}px, 100% - ${slider_width}px)`
    slider.style.width = `${slider_width}px`
    slider.style.backgroundColor = model.slider_color
    slider.setAttribute("aria-valuemin", Math.min(model.start, model.end))
    slider.setAttribute("aria-valuemax", model.end)
    slider.setAttribute("aria-valuenow", value)
    slider.setAttribute("aria-valuetext", `${value}%`)
  }

  function move(value) {
    model.value = Math.min(model.end, Math.max(model.start, value))
  }

  slider.onpointerdown = (event) => {
    if (!event.isPrimary || event.button !== 0) return
    slider.setPointerCapture(event.pointerId)
  }
  slider.onpointermove = (event) => {
    if (!event.isPrimary || !slider.hasPointerCapture(event.pointerId)) return
    const {left, width} = container.getBoundingClientRect()
    if (width) move(Math.floor(100 * (event.clientX - left) / width))
  }
  slider.onkeydown = (event) => {
    const {value, start, end} = model
    const positions = {
      ArrowLeft: value-1, ArrowDown: value-1, ArrowRight: value+1, ArrowUp: value+1,
      PageDown: value-10, PageUp: value+10, Home: start, End: end,
    }
    if (!Object.hasOwn(positions, event.key)) return
    event.preventDefault()
    move(positions[event.key])
  }

  mount()
  update()
  model.on("objects", mount)
  model.on(["value", "start", "end", "slider_color", "slider_width"], update)
}
