import "@kitware/vtk.js/Rendering/Profiles/All"
import "@kitware/vtk.js/IO/Core/DataAccessHelper/HttpDataAccessHelper"
import "@kitware/vtk.js/IO/Core/DataAccessHelper/JSZipDataAccessHelper"

import macro from "@kitware/vtk.js/macros"
import vtkDataArray from "@kitware/vtk.js/Common/Core/DataArray"
import vtkImageData from "@kitware/vtk.js/Common/DataModel/ImageData"
import vtkPolyData from "@kitware/vtk.js/Common/DataModel/PolyData"
import vtkOrientationMarkerWidget from "@kitware/vtk.js/Interaction/Widgets/OrientationMarkerWidget"
import vtkInteractorStyleTrackballCamera from "@kitware/vtk.js/Interaction/Style/InteractorStyleTrackballCamera"
import vtkActor from "@kitware/vtk.js/Rendering/Core/Actor"
import vtkAxesActor from "@kitware/vtk.js/Rendering/Core/AxesActor"
import vtkColorTransferFunction from "@kitware/vtk.js/Rendering/Core/ColorTransferFunction"
import vtkFollower from "@kitware/vtk.js/Rendering/Core/Follower"
import vtkGlyph3DMapper from "@kitware/vtk.js/Rendering/Core/Glyph3DMapper"
import vtkMapper from "@kitware/vtk.js/Rendering/Core/Mapper"
import vtkPixelSpaceCallbackMapper from "@kitware/vtk.js/Rendering/Core/PixelSpaceCallbackMapper"
import vtkRenderWindowInteractor from "@kitware/vtk.js/Rendering/Core/RenderWindowInteractor"
import vtkVolumeMapper from "@kitware/vtk.js/Rendering/Core/VolumeMapper"
import vtkSynchronizableRenderWindow from "@kitware/vtk.js/Rendering/Misc/SynchronizableRenderWindow"
import vtkOpenGLRenderWindow from "@kitware/vtk.js/Rendering/OpenGL/RenderWindow"
import vtkWidgetManager from "@kitware/vtk.js/Widgets/Core/WidgetManager"
import vtkInteractiveOrientationWidget from "@kitware/vtk.js/Widgets/Widgets3D/InteractiveOrientationWidget"

export {macro}

const ARRAY_TYPES = {
  uint8: Uint8Array,
  int8: Int8Array,
  uint16: Uint16Array,
  int16: Int16Array,
  uint32: Uint32Array,
  int32: Int32Array,
  float32: Float32Array,
  float64: Float64Array,
}

// The Python serializer emits classes vtk.js does not map out of the box.
const {vtkObjectManager} = vtkSynchronizableRenderWindow
vtkObjectManager.setTypeMapping("vtkVolumeMapper", vtkVolumeMapper.newInstance, vtkObjectManager.oneTimeGenericUpdater)
vtkObjectManager.setTypeMapping("vtkSmartVolumeMapper", vtkVolumeMapper.newInstance, vtkObjectManager.oneTimeGenericUpdater)
vtkObjectManager.setTypeMapping("vtkFollower", vtkFollower.newInstance, vtkObjectManager.genericUpdater)
vtkObjectManager.setTypeMapping("vtkOpenGLGlyph3DMapper", vtkGlyph3DMapper.newInstance, vtkObjectManager.genericUpdater)

const TEXT_POSITIONS = ["LowerLeft", "LowerRight", "UpperLeft", "UpperRight", "LowerEdge", "RightEdge", "LeftEdge", "UpperEdge"]

const COLORBAR_STYLE = {
  border: "none",
  cursor: "pointer",
  fontSize: "20px",
  padding: "0px 2px 0px 2px",
  maxHeight: "150px",
  height: "auto",
  backgroundColor: "rgba(255, 255, 255, 0.4)",
  borderRadius: "10px",
  margin: "2px",
  boxSizing: "border-box",
  overflow: "hidden",
  overflowY: "auto",
  transition: "width 0.1s linear",
  bottom: "0px",
  position: "absolute",
}

// Camera properties that are internal to vtk.js or derived from others.
const CAMERA_IGNORED = [
  "cameraLightTransform", "classHierarchy", "vtkObject", "vtkCamera", "viewPlaneNormal",
  "flattenedDepIds", "managedInstanceId", "directionOfProjection",
]

function applyStyle(el, style) {
  for (const key of Object.keys(style)) {
    el.style[key] = style[key]
  }
}

export function hexToRGB(color) {
  return [
    parseInt(color.slice(1, 3), 16) / 255,
    parseInt(color.slice(3, 5), 16) / 255,
    parseInt(color.slice(5, 7), 16) / 255,
  ]
}

function valToHex(val) {
  const hex = Math.min(Math.max(Math.round(val), 0), 255).toString(16)
  return hex.length == 2 ? hex : `0${hex}`
}

function rgbToHex(r, g, b) {
  return `#${valToHex(r)}${valToHex(g)}${valToHex(b)}`
}

function linspace(start, end, num) {
  if (num <= 1) {
    return [start]
  }
  const step = (end - start) / (num - 1)
  return Array.from({length: num}, (_, i) => start + step * i)
}

export function vtkLutToMapper(vtk_lut) {
  // Only linear transfer functions are supported
  const {scale, nodes} = vtk_lut.get("scale", "nodes")
  if (scale !== vtkColorTransferFunction.Scale.LINEAR) {
    throw new Error("Error transfer function scale not handle")
  }
  const x = nodes.map((a) => a.x)
  const low = Math.min(...x)
  const high = Math.max(...x)
  const rgb = [0, 0, 0]
  const palette = linspace(low, high, 255).map((val) => {
    vtk_lut.getColor(val, rgb)
    return rgbToHex(rgb[0] * 255, rgb[1] * 255, rgb[2] * 255)
  })
  return {low, high, palette}
}

function base64ToArrayBuffer(b64) {
  const binary = atob(b64)
  const bytes = new Uint8Array(binary.length)
  for (let i = 0; i < binary.length; i++) {
    bytes[i] = binary.charCodeAt(i)
  }
  return bytes.buffer
}

export function data2VTKImageData(data) {
  const source = vtkImageData.newInstance({spacing: data.spacing})
  source.setDimensions(data.dims)
  source.setOrigin(data.origin != null ? data.origin : data.dims.map((v) => v / 2))
  const dataArray = vtkDataArray.newInstance({
    name: "scalars",
    numberOfComponents: 1,
    values: new ARRAY_TYPES[data.dtype](base64ToArrayBuffer(data.buffer)),
  })
  source.getPointData().setScalars(dataArray)
  return source
}

function majorAxis(vec3, idxA, idxB) {
  const axis = [0, 0, 0]
  const idx = Math.abs(vec3[idxA]) > Math.abs(vec3[idxB]) ? idxA : idxB
  axis[idx] = vec3[idx] > 0 ? 1 : -1
  return axis
}

function cartesianProduct(...arrays) {
  return arrays.reduce((acc, curr) => {
    return [...acc].flatMap((c) => curr.map((n) => [].concat(c, n)))
  })
}

// Copies the styles vtk.js injects into the document head into the shadow
// root the component renders in, so its UI widgets are styled.
export function adoptInjectedStyles(el, marker) {
  const root = el.getRootNode()
  if (!(root instanceof ShadowRoot)) {
    return
  }
  for (const style of document.head.querySelectorAll("style")) {
    if (style.textContent.includes(marker) && !root.querySelector(`style[data-vtk-style="${marker}"]`)) {
      const clone = style.cloneNode(true)
      clone.dataset.vtkStyle = marker
      root.appendChild(clone)
    }
  }
}

//------------------------//
// Colorbar
//------------------------//

class VTKColorBar {
  constructor(parent, mapper, options = {}) {
    this.parent = parent
    this.mapper = mapper
    this.options = {ticksNum: 5, fontFamily: "Arial", fontSize: "12px", ticksSize: 2, ...options}
    this.canvas = document.createElement("canvas")
    this.canvas.style.width = "100%"
    this.parent.appendChild(this.canvas)
    this.ctx = this.canvas.getContext("2d")
    this.ctx.font = `${this.options.fontSize} ${this.options.fontFamily}`
    this.ctx.lineWidth = this.options.ticksSize
    if (!this.options.height) {
      this.options.height = `${(this.font_height + 1) * 4}px`
    }
    this.canvas.style.height = this.options.height
    this.draw_colorbar()
  }

  get values() {
    return linspace(this.mapper.low, this.mapper.high, this.options.ticksNum)
  }

  get ticks() {
    return this.values.map((v) => v.toExponential(3))
  }

  get title() {
    return this.mapper.name ?? "scalars"
  }

  get font_height() {
    let font_height = 0
    for (const val of this.values) {
      const {actualBoundingBoxAscent, actualBoundingBoxDescent} = this.ctx.measureText(`${val}`)
      font_height = Math.max(font_height, actualBoundingBoxAscent + actualBoundingBoxDescent)
    }
    return font_height
  }

  draw_colorbar() {
    this.canvas.width = this.canvas.clientWidth
    this.canvas.height = this.canvas.clientHeight
    const {palette} = this.mapper
    this.ctx.font = `${this.options.fontSize} ${this.options.fontFamily}`
    const font_height = this.font_height

    this.ctx.save()
    const image = document.createElement("canvas")
    image.width = palette.length
    image.height = 1
    const image_ctx = image.getContext("2d")
    palette.forEach((color, i) => {
      image_ctx.fillStyle = color
      image_ctx.fillRect(i, 0, 1, 1)
    })
    this.ctx.imageSmoothingEnabled = false
    this.ctx.drawImage(image, 0, 2 * (font_height + 1) + 1, this.canvas.width, this.canvas.height)
    this.ctx.restore()

    this.ctx.save()
    this.ctx.textAlign = "center"
    this.ctx.fillText(this.title, this.canvas.width / 2, font_height + 1)
    this.ctx.restore()

    this.ctx.save()
    const tick_x_positions = linspace(0, this.canvas.width, 5)
    tick_x_positions.forEach((xpos, idx) => {
      let xpos_tick = xpos
      if (idx == 0) {
        xpos_tick = xpos + Math.ceil(this.ctx.lineWidth / 2)
        this.ctx.textAlign = "left"
      } else if (idx == tick_x_positions.length - 1) {
        xpos_tick = xpos - Math.ceil(this.ctx.lineWidth / 2)
        this.ctx.textAlign = "right"
      } else {
        this.ctx.textAlign = "center"
      }
      this.ctx.moveTo(xpos_tick, 2 * (font_height + 1))
      this.ctx.lineTo(xpos_tick, 2 * (font_height + 1) + 5)
      this.ctx.stroke()
      this.ctx.fillText(`${this.ticks[idx]}`, xpos, 2 * (font_height + 1))
    })
    this.ctx.restore()
  }
}

//------------------------//
// Axes
//------------------------//

// In-place transpose of a 4x4 matrix
function transpose4(m) {
  for (let i = 0; i < 4; i++) {
    for (let j = i + 1; j < 4; j++) {
      const tmp = m[i * 4 + j]
      m[i * 4 + j] = m[j * 4 + i]
      m[j * 4 + i] = tmp
    }
  }
}

// Transforms a point by a column-major 4x4 matrix, including the perspective divide
function transformPoint([x, y, z], m) {
  const wh = m[3] * x + m[7] * y + m[11] * z + m[15]
  const w = wh === 0 || Number.isNaN(wh) ? 1 : wh
  return [
    (m[0] * x + m[4] * y + m[8] * z + m[12]) / w,
    (m[1] * x + m[5] * y + m[9] * z + m[13]) / w,
    (m[2] * x + m[6] * y + m[10] * z + m[14]) / w,
  ]
}

function makePolyData(points, lines) {
  const polydata = vtkPolyData.newInstance()
  polydata.getPoints().setData(Float32Array.from(points), 3)
  polydata.getLines().setData(Uint32Array.from(lines))
  return polydata
}

class VTKAxes {
  constructor(spec) {
    const ticker = (t) => (t == null ? null : {...t, ticks: t.ticks == null ? [] : Array.from(t.ticks)})
    this.origin = spec.origin == null ? null : Array.from(spec.origin)
    this.xticker = ticker(spec.xticker)
    this.yticker = ticker(spec.yticker)
    this.zticker = ticker(spec.zticker)
    this.digits = spec.digits ?? 1
    this.show_grid = spec.show_grid ?? true
    this.grid_opacity = spec.grid_opacity ?? 0.1
    this.axes_opacity = spec.axes_opacity ?? 1
    this.fontsize = spec.fontsize ?? 12
  }

  get xticks() { return this.xticker ? this.xticker.ticks : [] }
  get yticks() { return this.yticker ? this.yticker.ticks : [] }
  get zticks() { return this.zticker ? this.zticker.ticks : [] }

  _labels(ticker, ticks) {
    return ticker?.labels ? ticker.labels : ticks.map((elem) => elem.toFixed(this.digits))
  }

  get xlabels() { return this._labels(this.xticker, this.xticks) }
  get ylabels() { return this._labels(this.yticker, this.yticks) }
  get zlabels() { return this._labels(this.zticker, this.zticks) }

  _make_grid_lines(n, m, offset) {
    const out = []
    for (let i = 0; i < n - 1; i++) {
      for (let j = 0; j < m - 1; j++) {
        const v0 = i * m + j + offset
        const v1 = i * m + j + 1 + offset
        const v2 = (i + 1) * m + j + 1 + offset
        const v3 = (i + 1) * m + j + offset
        out.push([5, v0, v1, v2, v3, v0])
      }
    }
    return out
  }

  _create_grid_axes() {
    const {xticks, yticks, zticks, origin} = this
    const pts = [
      cartesianProduct(xticks, yticks, [origin[2]]),
      cartesianProduct([origin[0]], yticks, zticks),
      cartesianProduct(xticks, [origin[1]], zticks),
    ]
    const polys = []
    let offset = 0
    polys.push(this._make_grid_lines(xticks.length, yticks.length, offset))
    offset += xticks.length * yticks.length
    polys.push(this._make_grid_lines(yticks.length, zticks.length, offset))
    offset += yticks.length * zticks.length
    polys.push(this._make_grid_lines(xticks.length, zticks.length, offset))

    const gridMapper = vtkMapper.newInstance()
    const gridActor = vtkActor.newInstance()
    gridMapper.setInputData(makePolyData(pts.flat(2), polys.flat(2)))
    gridActor.setMapper(gridMapper)
    gridActor.getProperty().setOpacity(this.grid_opacity)
    gridActor.setVisibility(this.show_grid)
    return gridActor
  }

  create_axes(canvas) {
    if (this.origin == null) {
      return {psActor: null, axesActor: null, gridActor: null}
    }
    const {xticks, yticks, zticks, origin} = this
    const points = [
      cartesianProduct(xticks, [origin[1]], [origin[2]]),
      cartesianProduct([origin[0]], yticks, [origin[2]]),
      cartesianProduct([origin[0]], [origin[1]], zticks),
    ].flat(2)
    const nx = xticks.length
    const ny = yticks.length
    const nz = zticks.length
    const axesPolyData = makePolyData(points, [
      2, 0, nx - 1,
      2, nx, nx + ny - 1,
      2, nx + ny, nx + ny + nz - 1,
    ])
    const psMapper = vtkPixelSpaceCallbackMapper.newInstance()
    psMapper.setInputData(axesPolyData)
    psMapper.setUseZValues(true)
    psMapper.setCallback((coordsList, camera, aspect) => {
      const textCtx = canvas.getContext("2d")
      if (!textCtx) {
        return
      }
      const dims = {
        height: canvas.clientHeight * window.devicePixelRatio,
        width: canvas.clientWidth * window.devicePixelRatio,
      }
      const dataPoints = psMapper.getInputData().getPoints()
      const viewMatrix = camera.getViewMatrix()
      transpose4(viewMatrix)
      const projMatrix = camera.getProjectionMatrix(aspect, -1, 1)
      transpose4(projMatrix)
      textCtx.clearRect(0, 0, dims.width, dims.height)
      coordsList.forEach((xy, idx) => {
        const pdPoint = dataPoints.getPoint(idx)
        const vc = transformPoint(pdPoint, viewMatrix)
        vc[2] += 0.05
        const projected = transformPoint(vc, projMatrix)
        if (projected[2] - 0.001 < xy[3]) {
          textCtx.font = "30px serif"
          textCtx.textAlign = "center"
          textCtx.textBaseline = "alphabetic"
          textCtx.fillText(".", xy[0], dims.height - xy[1] + 2)
          textCtx.font = `${this.fontsize * window.devicePixelRatio}px serif`
          textCtx.textAlign = "right"
          textCtx.textBaseline = "top"
          let label
          if (idx < nx) {
            label = this.xlabels[idx]
          } else if (idx < nx + ny) {
            label = this.ylabels[idx - nx]
          } else {
            label = this.zlabels[idx - (nx + ny)]
          }
          textCtx.fillText(`${label}`, xy[0], dims.height - xy[1])
        }
      })
    })
    const psActor = vtkActor.newInstance()
    psActor.setMapper(psMapper)

    const axesMapper = vtkMapper.newInstance()
    axesMapper.setInputData(axesPolyData)
    const axesActor = vtkActor.newInstance()
    axesActor.setMapper(axesMapper)
    axesActor.getProperty().setOpacity(this.axes_opacity)

    return {psActor, axesActor, gridActor: this._create_grid_axes()}
  }
}

//------------------------//
// Synchronized full screen render window
//------------------------//

function panelFullScreenRenderWindowSynchronized(publicAPI, model) {
  model.renderWindow = vtkSynchronizableRenderWindow.newInstance({
    synchronizerContext: model.synchronizerContext,
  })

  model.openGLRenderWindow = vtkOpenGLRenderWindow.newInstance()
  model.openGLRenderWindow.setContainer(model.container)
  model.renderWindow.addView(model.openGLRenderWindow)

  model.interactor = vtkRenderWindowInteractor.newInstance()
  model.interactor.setInteractorStyle(vtkInteractorStyleTrackballCamera.newInstance())
  model.interactor.setView(model.openGLRenderWindow)
  model.interactor.initialize()
  model.interactor.bindEvents(model.container)

  publicAPI.getRenderer = () => model.renderWindow.getRenderers()[0]

  publicAPI.delete = macro.chain(
    model.openGLRenderWindow.delete,
    publicAPI.delete,
  )

  publicAPI.resize = () => {
    const dims = model.container.getBoundingClientRect()
    const devicePixelRatio = window.devicePixelRatio || 1
    model.openGLRenderWindow.setSize(
      Math.floor(dims.width * devicePixelRatio),
      Math.floor(dims.height * devicePixelRatio),
    )
    if (model.resizeCallback) {
      model.resizeCallback(dims)
    }
    model.renderWindow.render()
  }

  publicAPI.setResizeCallback = (cb) => {
    model.resizeCallback = cb
    publicAPI.resize()
  }

  if (model.listenWindowResize) {
    window.addEventListener("resize", publicAPI.resize)
  }
  publicAPI.resize()
}

export const FullScreenRenderWindowSynchronized = {
  newInstance: macro.newInstance((publicAPI, model, initialValues = {}) => {
    Object.assign(model, {
      listenWindowResize: true,
      resizeCallback: null,
    }, initialValues)
    macro.obj(publicAPI, model)
    macro.get(publicAPI, model, [
      "renderWindow",
      "openGLRenderWindow",
      "interactor",
      "rootContainer",
      "container",
      "synchronizerContext",
    ])
    panelFullScreenRenderWindowSynchronized(publicAPI, model)
  }),
}

//------------------------//
// Base view
//------------------------//

export class VTKBaseView {
  constructor({model, el, view}) {
    this.model = model
    this.el = el
    this.view = view
    this._camera_callbacks = []
    this._render_frame = null
    this._renderable = true
    this._setting_camera = false
    this._rendered = false
    this._orientationWidget = null
    this._widgetManager = null
    this._axes = null
    this._vtk_renwin = null
    this._annotations_container = null
    this._key_listeners = null
    this.root = document.createElement("div")
    applyStyle(this.root, {position: "relative", width: "100%", height: "100%"})
    this.el.appendChild(this.root)
  }

  render() {
    this.connect_signals()
    this.build()
    this.model.on("after_layout", () => this.after_layout())
    this.model.on("resize", () => this.after_layout())
    this.model.on("remove", () => this.teardown())
  }

  connect_signals() {
    this.model.on("orientation_widget", () => {
      this._orientation_widget_visibility(this.model.orientation_widget)
    })
    this.model.on("camera", () => {
      if (!this._setting_camera) {
        this._set_camera_state()
        this._vtk_render()
      }
    })
    this.model.on("axes", () => {
      this._delete_axes()
      this._set_axes()
      this._vtk_render()
    })
    this.model.on("color_mappers", () => this._add_colorbars())
  }

  build() {
    this._rendered = false
    this._orientationWidget = null
    this._widgetManager = null
    this._axes = null
    this._vtk_container = document.createElement("div")
    applyStyle(this._vtk_container, {position: "absolute", top: "0", left: "0", width: "100%", height: "100%"})
    this.root.appendChild(this._vtk_container)
    this.init_vtk_renwin()
    this._init_annotations_container()
    this._vtk_renwin.getInteractor().onEndAnimation(() => this._get_camera_state())
    this._remove_default_key_binding()
    this._bind_key_events()
    this.plot()
    this.root.appendChild(this._annotations_container)
    this._expose_model_api()
  }

  // JS callbacks (jslink, jscallback) receive the Bokeh model, the render
  // window and actors are made available on it as in the Panel VTK models.
  _expose_model_api() {
    const bk_model = this.view.model
    bk_model.renderer_el = this._vtk_renwin
    bk_model.getActors = (ptr_ref) => this.get_actors(ptr_ref)
  }

  get_actors() {
    return this._vtk_renwin.getRenderer().getActors()
  }

  rebuild() {
    this.teardown()
    this.root.replaceChildren()
    this.build()
    this.after_layout()
  }

  after_layout() {
    if (this._vtk_renwin == null) {
      return
    }
    if (this._renderable) {
      const {width, height} = this._vtk_container.getBoundingClientRect()
      const [w, h] = this._vtk_renwin.getInteractor().getView().getSize()
      const ratio = window.devicePixelRatio || 1
      // vtk.js renders on every resize, even when the canvas size hasn't changed.
      if (w !== Math.floor(width * ratio) || h !== Math.floor(height * ratio)) {
        this._vtk_renwin.resize()
      }
    }
    if (!this._rendered) {
      this._add_colorbars()
      this._add_annotations()
      this._rendered = true
    }
  }

  teardown() {
    cancelAnimationFrame(this._render_frame)
    this._render_frame = null
    this._unsubscribe_camera_cb()
    this._unbind_key_events()
    this._delete_axes()
    if (this._vtk_renwin == null) {
      return
    }
    window.removeEventListener("resize", this._vtk_renwin.resize)
    if (this._orientationWidget != null) {
      this._orientationWidget.delete()
      this._orientationWidget = null
    }
    if (this._widgetManager != null) {
      this._widgetManager.delete()
      this._widgetManager = null
    }
    const interactor = this._vtk_renwin.getInteractor()
    const gl = interactor.getView().getContext()
    interactor.delete()
    this._vtk_renwin.delete()
    // vtk.js detaches the canvas but leaves the context alive until GC.
    gl?.getExtension("WEBGL_lose_context")?.loseContext()
    if (this.view.model.renderer_el === this._vtk_renwin) {
      delete this.view.model.renderer_el
      delete this.view.model.getActors
    }
    this._vtk_renwin = null
  }

  init_vtk_renwin() {
    throw new Error("init_vtk_renwin must be implemented by subclasses")
  }

  plot() {
    throw new Error("plot must be implemented by subclasses")
  }

  _add_colorbars() {
    this.root.querySelector(".vtk_info")?.remove()
    const color_mappers = this.model.color_mappers || []
    if (color_mappers.length < 1) {
      return
    }

    const toggle = document.createElement("button")
    toggle.type = "button"
    toggle.classList.add("vtk_info")
    toggle.setAttribute("aria-label", "Colorbars")
    applyStyle(toggle, COLORBAR_STYLE)
    toggle.style.width = "350px"
    this.root.appendChild(toggle)

    const canvases = color_mappers.map((mapper) => new VTKColorBar(toggle, mapper).canvas)
    const setExpanded = (expanded) => {
      toggle.setAttribute("aria-expanded", String(expanded))
      toggle.style.height = expanded ? "auto" : "30px"
      toggle.style.width = expanded ? "350px" : "30px"
      toggle.replaceChildren(...(expanded ? canvases : ["..."]))
    }
    setExpanded(false)
    toggle.addEventListener("click", () => setExpanded(toggle.getAttribute("aria-expanded") !== "true"))
  }

  _init_annotations_container() {
    this._annotations_container = document.createElement("div")
    applyStyle(this._annotations_container, {
      position: "absolute", width: "100%", height: "100%", top: "0", left: "0", pointerEvents: "none",
    })
  }

  _add_annotations() {
    if (this._annotations_container == null) {
      return
    }
    this._annotations_container.replaceChildren()
    const annotations = this.model._annotations
    if (annotations == null) {
      return
    }
    for (const annotation of annotations) {
      const {viewport, color, fontSize, fontFamily} = annotation
      for (const pos of TEXT_POSITIONS) {
        const text = annotation[pos]
        if (!text) {
          continue
        }
        const div = document.createElement("div")
        div.textContent = text
        const {style} = div
        style.position = "absolute"
        style.color = `rgb(${color.map((val) => 255 * val).join(",")})`
        style.fontSize = `${fontSize}px`
        style.padding = "5px"
        style.fontFamily = fontFamily
        style.width = "fit-content"
        if (pos == "UpperLeft") {
          style.top = `${(1 - viewport[3]) * 100}%`
          style.left = `${viewport[0] * 100}%`
        } else if (pos == "UpperRight") {
          style.top = `${(1 - viewport[3]) * 100}%`
          style.right = `${(1 - viewport[2]) * 100}%`
        } else if (pos == "LowerLeft") {
          style.bottom = `${viewport[1] * 100}%`
          style.left = `${viewport[0] * 100}%`
        } else if (pos == "LowerRight") {
          style.bottom = `${viewport[1] * 100}%`
          style.right = `${(1 - viewport[2]) * 100}%`
        } else if (pos == "UpperEdge") {
          style.top = `${(1 - viewport[3]) * 100}%`
          style.left = `${(viewport[0] + (viewport[2] - viewport[0]) / 2) * 100}%`
          style.transform = "translateX(-50%)"
        } else if (pos == "LowerEdge") {
          style.bottom = `${viewport[1] * 100}%`
          style.left = `${(viewport[0] + (viewport[2] - viewport[0]) / 2) * 100}%`
          style.transform = "translateX(-50%)"
        } else if (pos == "LeftEdge") {
          style.left = `${viewport[0] * 100}%`
          style.top = `${(1 - viewport[3] + (viewport[3] - viewport[1]) / 2) * 100}%`
          style.transform = "translateY(-50%)"
        } else if (pos == "RightEdge") {
          style.right = `${(1 - viewport[2]) * 100}%`
          style.top = `${(1 - viewport[3] + (viewport[3] - viewport[1]) / 2) * 100}%`
          style.transform = "translateY(-50%)"
        }
        this._annotations_container.appendChild(div)
      }
    }
  }

  get _vtk_camera_state() {
    const vtk_camera = this._vtk_renwin.getRenderer()?.getActiveCamera()
    if (!vtk_camera) {
      return undefined
    }
    const state = {}
    for (const [key, value] of Object.entries(vtk_camera.get())) {
      if (CAMERA_IGNORED.includes(key)) {
        continue
      } else if (ArrayBuffer.isView(value)) {
        state[key] = Array.from(value)
      } else if (value === null || typeof value !== "object" || Array.isArray(value)) {
        state[key] = value
      }
    }
    return state
  }

  get _axes_canvas() {
    let axes_canvas = this._vtk_container.querySelector(".axes-canvas")
    if (!axes_canvas) {
      axes_canvas = document.createElement("canvas")
      applyStyle(axes_canvas, {position: "absolute", top: "0", left: "0", width: "100%", height: "100%", pointerEvents: "none"})
      axes_canvas.classList.add("axes-canvas")
      this._vtk_container.appendChild(axes_canvas)
      this._vtk_renwin.setResizeCallback(() => {
        const dims = this._vtk_container.getBoundingClientRect()
        axes_canvas.setAttribute("width", Math.floor(dims.width * window.devicePixelRatio).toFixed())
        axes_canvas.setAttribute("height", Math.floor(dims.height * window.devicePixelRatio).toFixed())
      })
    }
    return axes_canvas
  }

  _bind_key_events() {
    const add = () => {
      if (!this.model.enable_keybindings || this._vtk_renwin == null) {
        return
      }
      const interactor = this._vtk_renwin.getInteractor()
      document.addEventListener("keypress", interactor.handleKeyPress)
      document.addEventListener("keydown", interactor.handleKeyDown)
      document.addEventListener("keyup", interactor.handleKeyUp)
    }
    const remove = () => this._remove_default_key_binding()
    this.root.addEventListener("mouseenter", add)
    this.root.addEventListener("mouseleave", remove)
    this._key_listeners = {add, remove}
  }

  _unbind_key_events() {
    if (this._key_listeners) {
      this.root.removeEventListener("mouseenter", this._key_listeners.add)
      this.root.removeEventListener("mouseleave", this._key_listeners.remove)
      this._key_listeners = null
    }
    this._remove_default_key_binding()
  }

  // vtk.js binds key events on the document, they are only enabled while
  // the pointer is over the view and enable_keybindings is set.
  _remove_default_key_binding() {
    if (this._vtk_renwin == null) {
      return
    }
    const interactor = this._vtk_renwin.getInteractor()
    document.removeEventListener("keypress", interactor.handleKeyPress)
    document.removeEventListener("keydown", interactor.handleKeyDown)
    document.removeEventListener("keyup", interactor.handleKeyUp)
  }

  _create_orientation_widget() {
    if (!this.model.orientation_widget || !this._renderable) {
      return
    }
    const axes = vtkAxesActor.newInstance()
    this._orientationWidget = vtkOrientationMarkerWidget.newInstance({
      actor: axes,
      interactor: this._vtk_renwin.getInteractor(),
    })
    this._orientationWidget.setViewportCorner(vtkOrientationMarkerWidget.Corners.BOTTOM_RIGHT)
    this._orientationWidget.setViewportSize(0.15)
    this._orientationWidget.setMinPixelSize(75)
    this._orientationWidget.setMaxPixelSize(300)
    this._orientationWidget.setEnabled(true)
    if (this.model.interactive_orientation_widget) {
      this._make_orientation_widget_interactive()
    }
  }

  _make_orientation_widget_interactive() {
    this._widgetManager = vtkWidgetManager.newInstance()
    this._widgetManager.setRenderer(this._orientationWidget.getRenderer())

    const axes = this._orientationWidget.getActor()
    const widget = vtkInteractiveOrientationWidget.newInstance()
    widget.placeWidget(axes.getBounds())
    widget.setBounds(axes.getBounds())
    widget.setPlaceFactor(1)

    const vw = this._widgetManager.addWidget(widget)
    vw.onOrientationChange(({direction}) => {
      const camera = this._vtk_renwin.getRenderer().getActiveCamera()
      const focalPoint = camera.getFocalPoint()
      const position = camera.getPosition()
      const viewUp = camera.getViewUp()
      const distance = Math.sqrt(
        (position[0] - focalPoint[0]) ** 2 +
        (position[1] - focalPoint[1]) ** 2 +
        (position[2] - focalPoint[2]) ** 2,
      )
      camera.setPosition(
        focalPoint[0] + direction[0] * distance,
        focalPoint[1] + direction[1] * distance,
        focalPoint[2] + direction[2] * distance,
      )
      if (direction[0]) {
        camera.setViewUp(majorAxis(viewUp, 1, 2))
      }
      if (direction[1]) {
        camera.setViewUp(majorAxis(viewUp, 0, 2))
      }
      if (direction[2]) {
        camera.setViewUp(majorAxis(viewUp, 0, 1))
      }
      this._vtk_renwin.getRenderer().resetCameraClippingRange()
      this._vtk_render()
      this._get_camera_state()
    })
  }

  _delete_axes() {
    if (!this._axes || this._vtk_renwin == null) {
      return
    }
    for (const actor of Object.values(this._axes)) {
      if (actor) {
        this._vtk_renwin.getRenderer().removeActor(actor)
      }
    }
    this._axes = null
    const canvas = this._axes_canvas
    const textCtx = canvas.getContext("2d")
    if (textCtx) {
      textCtx.clearRect(0, 0, canvas.clientWidth * window.devicePixelRatio, canvas.clientHeight * window.devicePixelRatio)
    }
  }

  _get_camera_state() {
    if (!this._setting_camera && this._vtk_renwin != null) {
      this._setting_camera = true
      this.model.camera = this._vtk_camera_state
      this._setting_camera = false
    }
  }

  _orientation_widget_visibility(visibility) {
    if (this._orientationWidget == null) {
      this._create_orientation_widget()
    }
    this._orientationWidget?.setEnabled(visibility)
    if (this._widgetManager != null) {
      if (visibility) {
        this._widgetManager.enablePicking()
      } else {
        this._widgetManager.disablePicking()
      }
    }
    this._vtk_render()
  }

  _set_axes() {
    const spec = this.model.axes
    if (spec == null || this._vtk_renwin == null || !this._vtk_renwin.getRenderer()) {
      return
    }
    const {psActor, axesActor, gridActor} = new VTKAxes(spec).create_axes(this._axes_canvas)
    if (psActor == null) {
      return
    }
    this._axes = {psActor, axesActor, gridActor}
    const renderer = this._vtk_renwin.getRenderer()
    renderer.addActor(psActor)
    renderer.addActor(axesActor)
    renderer.addActor(gridActor)
  }

  _set_camera_state() {
    if (this._setting_camera || this._vtk_renwin == null) {
      return
    }
    const renderer = this._vtk_renwin.getRenderer()
    if (renderer == null) {
      return
    }
    this._setting_camera = true
    const camera = this.model.camera
    if (camera && Object.keys(camera).length && JSON.stringify(camera) != JSON.stringify(this._vtk_camera_state)) {
      const {mtime, ...state} = camera
      renderer.getActiveCamera().set(state)
    }
    renderer.resetCameraClippingRange()
    this._setting_camera = false
  }

  _unsubscribe_camera_cb() {
    this._camera_callbacks.splice(0).forEach((cb) => cb.unsubscribe())
  }

  _vtk_render() {
    if (!this._renderable || this._vtk_renwin == null || this._render_frame != null) {
      return
    }
    this._render_frame = requestAnimationFrame(() => {
      this._render_frame = null
      this._orientationWidget?.updateMarkerOrientation()
      this._vtk_renwin.getRenderWindow().render()
    })
  }
}
