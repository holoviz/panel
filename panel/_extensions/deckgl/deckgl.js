import * as deckCore from "@deck.gl/core"
import * as deckLayers from "@deck.gl/layers"
import * as deckAgg from "@deck.gl/aggregation-layers"
import * as deckGeo from "@deck.gl/geo-layers"
import * as deckMesh from "@deck.gl/mesh-layers"
import * as deckExt from "@deck.gl/extensions"
import {JSONConverter} from "@deck.gl/json"
import {MapboxOverlay} from "@deck.gl/mapbox"
import * as carto from "@deck.gl/carto"
import * as lumaCore from "@luma.gl/core"
import * as lumaEngine from "@luma.gl/engine"
import * as loadersCore from "@loaders.gl/core"
import {CSVLoader} from "@loaders.gl/csv"
import {JSONLoader} from "@loaders.gl/json"
import {Tiles3DLoader} from "@loaders.gl/3d-tiles"
import maplibregl from "maplibre-gl"
import {makeTooltip} from "./tooltips.js"

const {Deck, FlyToInterpolator, WebMercatorViewport, COORDINATE_SYSTEM} = deckCore
const {registerLoaders} = loadersCore

const WEBGL_UNAVAILABLE = "This browser can't draw this map: WebGL is unavailable"
const MAPBOX_GL_VERSION = "3.0.1"

registerLoaders([Tiles3DLoader, CSVLoader, JSONLoader])

// Extract standard WebGL/WebGL2 numeric constants without vendoring a giant table.
const GL = {}
if (typeof WebGL2RenderingContext !== "undefined") {
  for (const key of Object.getOwnPropertyNames(WebGL2RenderingContext)) {
    const val = WebGL2RenderingContext[key]
    if (typeof val === "number") {
      GL[key] = val
    }
  }
}

let _webgl2 = null

// deck.gl 9 and MapLibre both need WebGL2. The probe context is released
// straight away because browsers cap the number of live contexts per page.
function webgl2_available() {
  if (_webgl2 == null) {
    try {
      const gl = document.createElement("canvas").getContext("webgl2")
      _webgl2 = gl != null
      gl?.getExtension("WEBGL_lose_context")?.loseContext()
    } catch {
      _webgl2 = false
    }
  }
  return _webgl2
}

// deck.gl reports a failed device to onError and then rethrows it from a
// promise nobody awaits, which would surface as an uncaught page error.
const _reported = new WeakSet()
if (typeof window !== "undefined") {
  window.addEventListener("unhandledrejection", (event) => {
    if (event.reason instanceof Object && _reported.has(event.reason)) {
      event.preventDefault()
    }
  })
}

function debounce(fn, delay) {
  let timeout = null
  const callback = (...args) => {
    clearTimeout(timeout)
    timeout = setTimeout(() => fn(...args), delay())
  }
  callback.cancel = () => clearTimeout(timeout)
  return callback
}

function unavailableEl() {
  const el = document.createElement("div")
  el.className = "deckgl-unavailable"
  el.style.cssText =
    "display: flex; align-items: center; justify-content: center; text-align: center; width: 100%; height: 100%; padding: 1em; box-sizing: border-box; opacity: 0.7;"
  el.setAttribute("role", "status")
  el.textContent = WEBGL_UNAVAILABLE
  return el
}

function extractClasses() {
  const classesDict = {}
  const modules = [deckCore, deckLayers, deckAgg, deckGeo, deckMesh, deckExt]
  for (const mod of modules) {
    for (const key of Object.keys(mod)) {
      if (key.charAt(0) === key.charAt(0).toUpperCase()) {
        classesDict[key] = mod[key]
      }
    }
  }
  if (carto?.CARTO_LAYERS) {
    for (const key of Object.keys(carto.CARTO_LAYERS)) {
      if (key.endsWith("Layer")) {
        classesDict[key] = carto.CARTO_LAYERS[key]
      }
    }
  }
  return classesDict
}

function extractFunctions() {
  const functionDict = {}
  if (carto?.CARTO_SOURCES) {
    for (const key of Object.keys(carto.CARTO_SOURCES)) {
      if (key.toLowerCase().endsWith("source")) {
        functionDict[key] = carto.CARTO_SOURCES[key]
      }
    }
  }
  return functionDict
}

// The bundle's own module instances, handed to layer module factories. A
// layer module that bundled its own copy of @deck.gl/core would define layers
// that fail deck.gl's `instanceof Layer` checks.
const LAYER_MODULE_IMPORTS = Object.freeze({
  "@deck.gl/core": deckCore,
  "@deck.gl/layers": deckLayers,
  "@deck.gl/aggregation-layers": deckAgg,
  "@deck.gl/geo-layers": deckGeo,
  "@deck.gl/mesh-layers": deckMesh,
  "@deck.gl/extensions": deckExt,
  "@deck.gl/carto": carto,
  "@luma.gl/core": lumaCore,
  "@luma.gl/engine": lumaEngine,
  "@loaders.gl/core": loadersCore,
})

const CONFIGURATION_KEYS = ["classes", "functions", "enumerations", "constants"]

// Keyed by module key so every pane on the page shares one set of classes;
// deck.gl matches layers across updates by constructor.
const LAYER_MODULES = new Map()

function importLayerModule(spec) {
  if (spec.source != null) {
    const url = URL.createObjectURL(new Blob([spec.source], {type: "text/javascript"}))
    return import(url).finally(() => URL.revokeObjectURL(url))
  }
  return import(new URL(spec.url, document.baseURI).href)
}

async function resolveLayerModule(spec) {
  const mod = await importLayerModule(spec)
  const exported = mod.default
  if (exported == null) {
    throw new Error(`Layer module "${spec.name}" has no default export.`)
  }
  const config = await (typeof exported === "function" ? exported(LAYER_MODULE_IMPORTS) : exported)
  if (config == null || typeof config !== "object") {
    throw new Error(`Layer module "${spec.name}" did not return a configuration object.`)
  }
  return CONFIGURATION_KEYS.some((key) => key in config) ? config : {classes: config}
}

function loadLayerModule(spec) {
  let loaded = LAYER_MODULES.get(spec.key)
  if (loaded == null) {
    loaded = resolveLayerModule(spec)
    LAYER_MODULES.set(spec.key, loaded)
    loaded.catch(() => LAYER_MODULES.delete(spec.key))
  }
  return loaded
}

function layerModulesKey(specs) {
  return JSON.stringify((specs || []).map((spec) => spec.key))
}

function toArrayBuffer(buffer) {
  if (buffer instanceof ArrayBuffer) {
    return buffer
  }
  if (ArrayBuffer.isView(buffer)) {
    const {byteOffset, byteLength} = buffer
    if (byteOffset === 0 && byteLength === buffer.buffer.byteLength) {
      return buffer.buffer
    }
    return buffer.buffer.slice(byteOffset, byteOffset + byteLength)
  }
  throw new TypeError("Layer message buffers must be ArrayBuffers or TypedArrays.")
}

function createConverter() {
  return new JSONConverter({
    configuration: {
      classes: extractClasses(),
      functions: extractFunctions(),
      enumerations: {
        COORDINATE_SYSTEM,
        GL,
      },
      constants: {
        Tiles3DLoader,
        CSVLoader,
        JSONLoader,
      },
    },
  })
}

const DTYPE_TO_ARRAY = {
  float32: Float32Array,
  float64: Float64Array,
  uint8: Uint8Array,
  uint8c: Uint8ClampedArray,
  int8: Int8Array,
  uint16: Uint16Array,
  int16: Int16Array,
  uint32: Uint32Array,
  int32: Int32Array,
}

// Return a native TypedArray view (zero-copy when already matching) because
// BokehJS NDArray subclasses TypedArrays and small columns may arrive as plain
// JS Arrays, whereas deck.gl/luma.gl 9 require native TypedArrays.
function toNativeTypedArray(raw, dtype) {
  const Ctor = (dtype && DTYPE_TO_ARRAY[dtype]) || null
  if (Ctor && raw instanceof Ctor) {
    return raw.constructor === Ctor ? raw : new Ctor(raw.buffer, raw.byteOffset, raw.length)
  }
  if (Ctor) {
    return new Ctor(raw)
  }
  for (const Typed of Object.values(DTYPE_TO_ARRAY)) {
    if (raw instanceof Typed) {
      return raw.constructor === Typed ? raw : new Typed(raw.buffer, raw.byteOffset, raw.length)
    }
  }
  return new Float32Array(raw)
}

function transformCdsToBinary(cds, spec) {
  const attributes = {}
  let length = null
  for (const [attrName, meta] of Object.entries(spec.attributes || {})) {
    const {dtype, ...attrProps} = meta
    const raw = cds.get_array(attrName)
    const value = toNativeTypedArray(raw, dtype)
    attributes[attrName] = {...attrProps, value}
    if (length == null) {
      if (raw?.shape != null && raw.shape.length > 0) {
        length = raw.shape[0]
      } else if (meta.size) {
        length = Math.floor(value.length / meta.size)
      }
    }
  }
  return {length: length ?? spec.length ?? 0, attributes}
}

// deck.gl uploads a texture whenever the image is a new object, so unchanged
// pixels have to map to the same one.
const IMAGES = new WeakMap()

function transformCdsToImage(cds) {
  // get_array would copy the pixels to a plain array without a shape.
  const raw = cds.get_column("image")
  let image = IMAGES.get(raw)
  if (image == null) {
    const [height, width] = raw.shape
    // deck.gl 9.4 can't size mipmaps for a plain {data, width, height} object.
    const pixels = new Uint8ClampedArray(raw.buffer, raw.byteOffset, raw.length)
    image = new ImageData(pixels, width, height)
    IMAGES.set(raw, image)
  }
  return image
}

function transformCdsToRecords(cds) {
  if (!cds) {
    return []
  }
  const columns = cds.columns()
  const cdsLength = cds.get_length()
  if (columns.length === 0 || cdsLength == null) {
    return []
  }
  const accessors = []
  for (const column of columns) {
    const array = cds.get_array(column)
    const shape = array[0] == null || array[0].shape == null ? null : array[0].shape
    if (shape != null && shape.length > 1 && typeof shape[0] === "number") {
      const width = shape[1]
      accessors.push([column, (i) => array.slice(i * width, i * width + width)])
    } else if (array.length !== cdsLength && array.length % cdsLength === 0) {
      const offset = array.length / cdsLength
      accessors.push([column, (i) => array.slice(i * offset, i * offset + offset)])
    } else {
      accessors.push([column, (i) => array[i]])
    }
  }
  const records = new Array(cdsLength)
  for (let i = 0; i < cdsLength; i++) {
    const item = {}
    for (const [column, get] of accessors) {
      item[column] = get(i)
    }
    records[i] = item
  }
  return records
}

function sanitizePickedObject(obj, depth = 0) {
  if (obj == null || depth > 6) {
    return null
  }
  const kind = typeof obj
  if (kind === "string" || kind === "boolean") {
    return obj
  }
  if (kind === "number") {
    return Number.isFinite(obj) ? obj : null
  }
  if (ArrayBuffer.isView(obj)) {
    return Array.from(obj)
  }
  if (Array.isArray(obj)) {
    return obj.map((v) => sanitizePickedObject(v, depth + 1))
  }
  if (kind === "object") {
    const out = {}
    for (const [key, val] of Object.entries(obj)) {
      if (key.startsWith("__") || typeof val === "function" || typeof val === "symbol") {
        continue
      }
      out[key] = sanitizePickedObject(val, depth + 1)
    }
    return out
  }
  return null
}

let MAPBOX_GL_PROMISE = null

function loadMapboxGL() {
  if (typeof window !== "undefined" && window.mapboxgl) {
    return Promise.resolve(window.mapboxgl)
  }
  if (MAPBOX_GL_PROMISE == null) {
    MAPBOX_GL_PROMISE = new Promise((resolve, reject) => {
      const script = document.createElement("script")
      script.src = `https://api.mapbox.com/mapbox-gl-js/v${MAPBOX_GL_VERSION}/mapbox-gl.js`
      script.async = true
      script.onload = () => resolve(window.mapboxgl)
      script.onerror = (err) => {
        MAPBOX_GL_PROMISE = null
        reject(new Error(`Failed to load Mapbox GL JS: ${err}`))
      }
      document.head.appendChild(script)
    })
  }
  return MAPBOX_GL_PROMISE
}

function isMapboxStyle(mapStyle) {
  return typeof mapStyle === "string" && mapStyle.startsWith("mapbox://")
}

function mapCamera(viewState) {
  if (viewState?.longitude == null || viewState?.latitude == null) {
    return {}
  }
  const {longitude, latitude, zoom, pitch, bearing} = viewState
  const camera = {center: [longitude, latitude]}
  if (zoom != null) {
    camera.zoom = zoom
  }
  if (pitch != null) {
    camera.pitch = pitch
  }
  if (bearing != null) {
    camera.bearing = bearing
  }
  return camera
}

function withFiniteBounds(viewState) {
  // JSON turns deck.gl's unbounded longitudes into null, which clamps the camera.
  const bounds = viewState.maxBounds
  if (bounds === undefined || (
    Array.isArray(bounds) && bounds.length === 2 &&
    bounds.every(point => Array.isArray(point) && point.length === 2 && point.every(Number.isFinite))
  )) {
    return viewState
  }
  const {maxBounds, ...rest} = viewState
  return rest
}

function cleanViewState(viewState) {
  const out = {}
  if (!viewState || typeof viewState !== "object") {
    return out
  }
  for (const [k, v] of Object.entries(withFiniteBounds(viewState))) {
    if (
      v == null ||
      k === "nw" ||
      k === "se" ||
      k === "width" ||
      k === "height" ||
      k === "normalize" ||
      k.startsWith("transition")
    ) {
      continue
    }
    out[k] = v
  }
  return out
}

function extractOverlayProps(props, getTooltip) {
  const overlayProps = {...props, getTooltip}
  delete overlayProps.initialViewState
  delete overlayProps.viewState
  delete overlayProps.views
  delete overlayProps.controller
  delete overlayProps.width
  delete overlayProps.height
  delete overlayProps.onViewStateChange
  delete overlayProps.mapStyle
  delete overlayProps.mapProvider
  return overlayProps
}

export function render({model, view, el}) {
  let deck = null
  let overlay = null
  let map = null
  let jsonConverter
  let connectedSources = []
  let destroyed = false
  let renderGeneration = 0
  let currentMapStyleKey = null
  let currentViewState = {...withFiniteBounds(model.initialViewState || {}), ...cleanViewState(model.view_state)}
  let syncingViewStateFromClient = false
  let pendingUpdate = false
  let pendingRebuild = false
  let pendingJumpViewState = null
  let moduleConfigs = []
  let loadedModulesKey = layerModulesKey([])
  let loadingModulesKey = null
  const channels = new Map()

  function panelChannel(layerId) {
    let channel = channels.get(layerId)
    if (channel == null) {
      const listeners = new Set()
      channel = {
        layerId,
        listeners,
        send(msg = null, buffers = null) {
          model.send_msg({
            type: "layer_msg",
            layer: layerId,
            msg,
            buffers: Array.from(buffers ?? [], toArrayBuffer),
          })
        },
        onMessage(callback) {
          listeners.add(callback)
          return () => listeners.delete(callback)
        },
      }
      channels.set(layerId, channel)
    }
    return channel
  }

  function dispatchLayerMessage(msg) {
    const channel = channels.get(msg.layer)
    if (channel == null || channel.listeners.size === 0) {
      return
    }
    const buffers = (msg.buffers || []).map(toArrayBuffer)
    for (const callback of [...channel.listeners]) {
      try {
        callback(msg.msg ?? null, buffers)
      } catch (err) {
        console.error(err)
      }
    }
  }

  function makeConverter() {
    const converter = createConverter()
    for (const config of moduleConfigs) {
      converter.mergeConfiguration(config)
    }
    if (model.configuration) {
      try {
        const cfg = new Function(`return (${model.configuration})`)()
        converter.mergeConfiguration(cfg)
      } catch (err) {
        console.error(err)
      }
    }
    return converter
  }

  // Returns true while the layer modules the model asks for are loading;
  // an update is scheduled once they are available.
  function layerModulesPending() {
    const specs = model._layer_modules || []
    const key = layerModulesKey(specs)
    if (key === loadedModulesKey) {
      loadingModulesKey = null
      return false
    }
    if (key === loadingModulesKey) {
      return true
    }
    loadingModulesKey = key
    Promise.allSettled(specs.map(loadLayerModule)).then((results) => {
      if (destroyed || loadingModulesKey !== key) {
        return
      }
      moduleConfigs = []
      results.forEach((result, i) => {
        if (result.status === "fulfilled") {
          moduleConfigs.push(result.value)
        } else {
          console.error(`Failed to load DeckGL layer module "${specs[i].name}":`, result.reason)
        }
      })
      loadedModulesKey = key
      loadingModulesKey = null
      // Swapping the converter is enough: deck.gl matches layers by id and
      // constructor, and the classes are cached per page, so existing layers,
      // the camera and the WebGL context survive a module set change.
      jsonConverter = makeConverter()
      scheduleUpdate()
    })
    return true
  }

  const viewTimeout = () => model.throttle?.view || 200
  const viewCb = debounce((vs) => emitViewState(buildViewStatePayload(vs)), viewTimeout)
  const mapMoveCb = debounce(syncMapView, viewTimeout)
  const hoverCb = debounce((event) => emitPick("hover", event), () => model.throttle?.hover || 100)

  const syncViewHandles = () => {
    if (view) {
      view.deckGL = overlay || deck
      view._map = map
    }
  }

  function emitViewState(vs) {
    syncingViewStateFromClient = true
    try {
      model.view_state = vs
    } finally {
      syncingViewStateFromClient = false
    }
  }

  function buildViewStatePayload(vs) {
    const out = {...withFiniteBounds(vs)}
    delete out.normalize
    for (const p in out) {
      if (p.startsWith("transition")) {
        delete out[p]
      }
    }
    const width = out.width || el.clientWidth || 600
    const height = out.height || el.clientHeight || 400
    if (out.longitude != null && out.latitude != null && out.zoom != null) {
      const viewport = new WebMercatorViewport({...out, width, height})
      out.nw = viewport.unproject([0, 0])
      out.se = viewport.unproject([viewport.width, viewport.height])
    }
    return out
  }

  function mapToViewState(m) {
    const center = m.getCenter()
    const bounds = m.getBounds()
    const nw = bounds.getNorthWest()
    const se = bounds.getSouthEast()
    return {
      longitude: center.lng,
      latitude: center.lat,
      zoom: m.getZoom(),
      pitch: m.getPitch(),
      bearing: m.getBearing(),
      nw: [nw.lng, nw.lat],
      se: [se.lng, se.lat],
    }
  }

  function emitPick(type, event) {
    const coordinate = event.coordinate ? Array.from(event.coordinate) : null
    if (type === "hover" && coordinate == null) {
      return
    }
    const state = {coordinate, lngLat: coordinate, index: event.index}
    if (event.layer) {
      state.layer = event.layer.id
    }
    model[`${type}_state`] = state
    model.send_msg({
      type,
      coordinate,
      index: event.index ?? -1,
      layer: event.layer?.id ?? null,
      x: event.x ?? null,
      y: event.y ?? null,
      object: sanitizePickedObject(event.object),
    })
  }

  function jumpMap(viewState) {
    // deck.gl does not emit onViewStateChange when a new initialViewState is
    // applied, so the separate MapLibre/Mapbox basemap has to be moved explicitly.
    const camera = mapCamera(viewState)
    if (map && camera.center) {
      map.jumpTo(camera)
    }
  }

  function syncViewState(event) {
    currentViewState = cleanViewState(event.viewState)
    jumpMap(event.viewState)
    viewCb(event.viewState)
  }

  function applyCamera(target, duration = 0, {emit = true} = {}) {
    const cleaned = cleanViewState(target)
    if (cleaned.longitude == null || cleaned.latitude == null) {
      return
    }
    const base = map && overlay ? cleanViewState(mapToViewState(map)) : currentViewState
    const next = {...base, ...cleaned}
    currentViewState = next

    if (overlay && map) {
      const camera = mapCamera(next)
      if (duration > 0) {
        map.flyTo({...camera, duration})
      } else {
        map.jumpTo(camera)
        if (emit) {
          emitViewState(mapToViewState(map))
        }
      }
      return
    }

    if (deck) {
      if (duration > 0) {
        deck.setProps({
          initialViewState: {
            ...next,
            transitionDuration: duration,
            transitionInterpolator: new FlyToInterpolator(),
          },
        })
      } else {
        deck.setProps({initialViewState: {...next}})
        jumpMap(next)
        if (emit) {
          emitViewState(buildViewStatePayload(next))
        }
      }
    }
  }

  function applyFitBounds(bounds, padding = 40, maxZoom = null, duration = 0) {
    if (!Array.isArray(bounds) || bounds.length !== 2) {
      return
    }
    if (overlay && map) {
      const opts = {padding, duration}
      if (maxZoom != null) {
        opts.maxZoom = maxZoom
      }
      map.fitBounds(bounds, opts)
      if (duration <= 0) {
        currentViewState = cleanViewState(mapToViewState(map))
        emitViewState(mapToViewState(map))
      }
      return
    }

    const width = el.clientWidth || 600
    const height = el.clientHeight || 400
    const viewport = new WebMercatorViewport({width, height})
    const opts = {padding}
    if (maxZoom != null) {
      opts.maxZoom = maxZoom
    }
    const {longitude, latitude, zoom} = viewport.fitBounds(bounds, opts)
    applyCamera({longitude, latitude, zoom, pitch: 0, bearing: 0}, duration, {emit: true})
  }

  function resolveLayers() {
    const sources = model.data_sources || []
    const binaryPropsByIndex = new Map()
    const layers = (model.layers || []).map((layer, index) => {
      if (typeof layer.data === "number" && sources[layer.data]) {
        return {...layer, data: transformCdsToRecords(sources[layer.data])}
      }
      if (
        layer.data != null &&
        typeof layer.data === "object" &&
        layer.data.__panel_deckgl_binary__ &&
        sources[layer.data.source]
      ) {
        // Attach binary {length, attributes} after JSONConverter.convert() because
        // JSONConverter recursively clones plain data objects and strips TypedArrays.
        binaryPropsByIndex.set(index, {data: transformCdsToBinary(sources[layer.data.source], layer.data)})
        return {...layer, data: []}
      }
      if (layer.image?.__panel_deckgl_image__ && sources[layer.image.source]) {
        binaryPropsByIndex.set(index, {image: transformCdsToImage(sources[layer.image.source])})
        return {...layer, image: null}
      }
      return {...layer}
    })
    return {layers, binaryPropsByIndex}
  }

  function convertSpec(initialViewState = model.initialViewState) {
    const {layers, binaryPropsByIndex} = resolveLayers()
    const props = jsonConverter.convert({
      ...(model.spec || {}),
      layers,
      initialViewState: withFiniteBounds(initialViewState || {}),
      onViewStateChange: syncViewState,
      onClick: (event) => emitPick("click", event),
      onHover: hoverCb,
    })
    props.userData = {...props.userData, panelChannel}
    if (binaryPropsByIndex.size > 0 && Array.isArray(props.layers)) {
      props.layers = props.layers.map((layer, index) => {
        const binaryProps = binaryPropsByIndex.get(index)
        return binaryProps != null && typeof layer?.clone === "function"
          ? layer.clone(binaryProps)
          : layer
      })
    }
    return props
  }

  function dispose() {
    viewCb.cancel()
    hoverCb.cancel()
    mapMoveCb.cancel()
    if (overlay) {
      map.off("move", mapMoveCb)
      map.off("moveend", syncMapView)
      overlay.finalize()
      overlay = null
    }
    // finalize() leaves deck.gl's context alive until it is collected, and
    // Chrome evicts the oldest contexts past its limit.
    const gl = deck?.device?.gl
    deck?.finalize()
    gl?.getExtension("WEBGL_lose_context")?.loseContext()
    deck = null
    if (map) {
      const mapGl = map.painter?.context?.gl
      map.remove()
      mapGl?.getExtension("WEBGL_lose_context")?.loseContext()
      map = null
    }
    syncViewHandles()
  }

  function renderUnavailable() {
    dispose()
    el.replaceChildren()
    const container = document.createElement("div")
    container.className = "deckgl"
    container.style.width = "100%"
    container.style.height = "100%"
    container.appendChild(unavailableEl())
    el.appendChild(container)
  }

  function onDeckError(currentDeck, error, layer) {
    // Without a device deck.gl could not create its WebGL context, so
    // nothing will ever be drawn.
    if (layer == null && currentDeck != null && currentDeck.device == null) {
      console.warn(error)
      if (error instanceof Object) {
        _reported.add(error)
      }
      if (currentDeck === deck) {
        renderUnavailable()
      }
    } else {
      console.error(error)
    }
  }

  function syncMapView() {
    mapMoveCb.cancel()
    const vs = mapToViewState(map)
    currentViewState = cleanViewState(vs)
    emitViewState(vs)
  }

  function attachInterleavedOverlay(targetMap, props, getTooltip) {
    const createdOverlay = new MapboxOverlay({
      interleaved: true,
      ...extractOverlayProps(props, getTooltip),
      onError: (error) => console.error(error),
    })
    targetMap.addControl(createdOverlay)
    targetMap.on("move", mapMoveCb)
    targetMap.on("moveend", syncMapView)
    overlay = createdOverlay
    syncViewHandles()
  }

  function buildDeck(jumpViewState) {
    renderGeneration += 1
    const gen = renderGeneration
    dispose()
    el.replaceChildren()

    if (!webgl2_available()) {
      renderUnavailable()
      return
    }

    const container = document.createElement("div")
    container.className = "deckgl"
    container.style.position = "relative"
    container.style.width = "100%"
    container.style.height = "100%"
    el.appendChild(container)

    jsonConverter = makeConverter()

    const props = convertSpec(jumpViewState ?? currentViewState)
    const getTooltip = makeTooltip(model.tooltips, props.layers)
    const mapStyle = props.mapStyle
    currentMapStyleKey = JSON.stringify(mapStyle ?? null)
    currentViewState = cleanViewState(props.initialViewState)
    delete props.mapStyle
    delete props.mapProvider

    const useInterleaved = Boolean(model.interleaved) && mapStyle != null

    if (mapStyle != null) {
      const mapContainer = document.createElement("div")
      mapContainer.style.position = "absolute"
      mapContainer.style.inset = "0"
      mapContainer.style.width = "100%"
      mapContainer.style.height = "100%"
      container.appendChild(mapContainer)

      if (isMapboxStyle(mapStyle)) {
        const link = document.createElement("link")
        link.rel = "stylesheet"
        link.href = `https://api.mapbox.com/mapbox-gl-js/v${MAPBOX_GL_VERSION}/mapbox-gl.css`
        container.appendChild(link)
        loadMapboxGL()
          .then((mapboxgl) => {
            if (destroyed || gen !== renderGeneration) {
              return
            }
            try {
              map = new mapboxgl.Map({
                accessToken: model.mapbox_api_key || "",
                container: mapContainer,
                style: mapStyle,
                interactive: useInterleaved,
                ...mapCamera(currentViewState),
              })
              if (useInterleaved) {
                attachInterleavedOverlay(map, props, getTooltip)
              } else {
                syncViewHandles()
              }
            } catch (err) {
              if (/webgl/i.test(String(err))) {
                console.warn(err)
                renderUnavailable()
              } else {
                console.error(err)
              }
            }
          })
          .catch((err) => console.error(err))
        if (useInterleaved) {
          return
        }
      } else {
        // Positioned up front rather than on deck.gl's first view state
        // change, which only comes once its WebGL device has initialized.
        try {
          map = new maplibregl.Map({
            container: mapContainer,
            style: mapStyle,
            interactive: useInterleaved,
            ...mapCamera(props.initialViewState),
          })
        } catch (err) {
          if (/webgl/i.test(String(err))) {
            console.warn(err)
            renderUnavailable()
            return
          }
          throw err
        }
        if (useInterleaved) {
          attachInterleavedOverlay(map, props, getTooltip)
          return
        }
      }
      props.controller = props.controller ?? true
    }

    let created = null
    try {
      created = new Deck({
        ...props,
        parent: container,
        getTooltip,
        onError: (error, layer) => onDeckError(created, error, layer),
        width: "100%",
        height: "100%",
      })
    } catch (err) {
      if (/webgl/i.test(String(err))) {
        console.warn(err)
        renderUnavailable()
        return
      }
      console.error(err)
    }
    deck = created
    syncViewHandles()
  }

  function updateDeck({updateViewState = false} = {}) {
    const results = convertSpec()
    const getTooltip = makeTooltip(model.tooltips, results.layers)
    delete results.mapStyle
    delete results.mapProvider
    if (overlay) {
      overlay.setProps(extractOverlayProps(results, getTooltip))
      if (updateViewState && model.initialViewState) {
        currentViewState = cleanViewState(model.initialViewState)
        jumpMap(model.initialViewState)
      }
      return
    }
    if (!updateViewState) {
      delete results.initialViewState
    } else if (results.initialViewState) {
      currentViewState = cleanViewState(results.initialViewState)
    }
    deck.setProps({...results, getTooltip})
  }

  function resize() {
    if (deck != null) {
      deck.redraw(true)
    }
    if (map) {
      map.resize()
    }
  }

  function scheduleUpdate({rebuild = false, jumpViewState = null} = {}) {
    if (rebuild) {
      pendingRebuild = true
    }
    if (jumpViewState != null) {
      pendingJumpViewState = jumpViewState
    }
    if (pendingUpdate) {
      return
    }
    pendingUpdate = true
    queueMicrotask(() => {
      pendingUpdate = false
      // Checked before consuming the pending flags so a rebuild or camera
      // jump requested while modules load survives until the post-load update.
      if (destroyed || layerModulesPending()) {
        return
      }
      const doRebuild = pendingRebuild
      const jumpVs = pendingJumpViewState
      pendingRebuild = false
      pendingJumpViewState = null
      const nextMapStyleKey = JSON.stringify(model.spec?.mapStyle ?? null)
      if (doRebuild || (!deck && !overlay) || nextMapStyleKey !== currentMapStyleKey) {
        buildDeck(jumpVs)
      } else {
        updateDeck({updateViewState: jumpVs != null})
        if (jumpVs != null && !overlay) {
          jumpMap(jumpVs)
        }
      }
    })
  }

  const onSourceChange = () => scheduleUpdate()

  function disconnectSource(cds) {
    cds.properties.data.change.disconnect(onSourceChange)
    cds.streaming.disconnect(onSourceChange)
    cds.patching.disconnect(onSourceChange)
  }

  function connectSource(cds) {
    cds.properties.data.change.connect(onSourceChange)
    cds.streaming.connect(onSourceChange)
    cds.patching.connect(onSourceChange)
  }

  function connectSources(triggerUpdate = false) {
    const sources = model.data_sources || []
    for (const cds of connectedSources) {
      if (!sources.includes(cds)) {
        disconnectSource(cds)
      }
    }
    connectedSources = connectedSources.filter((cds) => sources.includes(cds))
    for (const cds of sources) {
      if (!connectedSources.includes(cds)) {
        connectSource(cds)
        connectedSources.push(cds)
      }
    }
    if (triggerUpdate) {
      scheduleUpdate()
    }
  }

  connectSources(false)
  if (!layerModulesPending()) {
    buildDeck()
  }

  model.on(["mapbox_api_key", "tooltips", "configuration", "interleaved"], () =>
    scheduleUpdate({rebuild: true})
  )
  model.on(["spec", "layers", "_layer_modules"], () => scheduleUpdate())
  model.on("initialViewState", () => scheduleUpdate({jumpViewState: model.initialViewState}))
  model.on("data_sources", () => connectSources(true))
  model.on("view_state", () => {
    if (syncingViewStateFromClient) {
      return
    }
    applyCamera(model.view_state, 0, {emit: false})
  })
  model.on("msg:custom", (msg) => {
    if (!msg || typeof msg !== "object") {
      return
    }
    if (msg.type === "fly_to") {
      applyCamera(msg.view_state, msg.duration ?? 1000, {emit: true})
    } else if (msg.type === "fit_bounds") {
      applyFitBounds(msg.bounds, msg.padding ?? 40, msg.max_zoom ?? null, msg.duration ?? 0)
    } else if (msg.type === "layer_msg") {
      dispatchLayerMessage(msg)
    }
  })
  model.on("after_layout", () => resize())
  model.on("resize", () => resize())

  model.on("remove", () => {
    destroyed = true
    for (const cds of connectedSources) {
      disconnectSource(cds)
    }
    connectedSources = []
    channels.clear()
    dispose()
  })
}
