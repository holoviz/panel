/*!
This file was adapted from https://github.com/uber/deck.gl/ the LICENSE
below is preserved to comply with the original license.

Copyright (c) 2015 - 2017 Uber Technologies, Inc.

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in
all copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN
THE SOFTWARE.
*/

const DEFAULT_STYLE = {
  fontFamily: '"Helvetica Neue", Helvetica, Arial, sans-serif',
  display: "flex",
  flex: "wrap",
  maxWidth: "500px",
  flexDirection: "column",
  zIndex: 2,
}

function isPlainObject(v) {
  return v != null && typeof v === "object" && !Array.isArray(v) && Object.getPrototypeOf(v) === Object.prototype
}

export function getTooltipDefault(pickedInfo) {
  if (!pickedInfo.picked) {
    return null
  }
  return {html: tabularize(pickedInfo.object), style: DEFAULT_STYLE}
}

const EXCLUDES = new Set(["position", "index"])

export function tabularize(json) {
  const dataTable = document.createElement("div")

  for (const key in json) {
    if (EXCLUDES.has(key)) {
      continue
    }
    const header = document.createElement("div")
    header.className = "header"
    header.textContent = key

    const valueElement = document.createElement("div")
    valueElement.className = "value"
    valueElement.textContent = toText(json[key])

    const row = document.createElement("div")
    setStyles(row, header, valueElement)
    row.appendChild(header)
    row.appendChild(valueElement)
    dataTable.appendChild(row)
  }

  return dataTable.innerHTML
}

function setStyles(row, header, value) {
  Object.assign(header.style, {
    fontWeight: 700,
    marginRight: "10px",
    flex: "1 1 0%",
  })

  Object.assign(value.style, {
    flex: "none",
    maxWidth: "250px",
    overflow: "hidden",
    whiteSpace: "nowrap",
    textOverflow: "ellipsis",
  })

  Object.assign(row.style, {
    display: "flex",
    flexDirection: "row",
    justifyContent: "space-between",
    alignItems: "stretch",
  })
}

export function toText(jsonValue) {
  let text
  if (Array.isArray(jsonValue) && jsonValue.length > 4) {
    text = `Array<${jsonValue.length}>`
  } else if (typeof jsonValue === "string") {
    text = jsonValue
  } else if (typeof jsonValue === "number") {
    text = String(jsonValue)
  } else {
    try {
      text = JSON.stringify(jsonValue)
    } catch {
      text = "<Non-Serializable Object>"
    }
  }
  const MAX_LENGTH = 50
  if (text.length > MAX_LENGTH) {
    text = text.slice(0, MAX_LENGTH)
  }
  return text
}

export function substituteIn(template, json) {
  // A replacement function keeps dollar signs literal and never expands data as a template.
  return template.replace(/{([^{}]+)}/g, (match, key) => {
    if (json == null) return match
    if (Object.hasOwn(json, key)) return json[key]
    const dot = key.indexOf(".")
    if (dot === -1) return match
    const parent = json[key.slice(0, dot)]
    const child = key.slice(dot + 1)
    return isPlainObject(parent) && Object.hasOwn(parent, child) ? parent[child] : match
  })
}

export function makeTooltip(tooltips, layers) {
  if (!tooltips) return null
  if (tooltips === true) return getTooltipDefault

  // Bokeh uses Maps for integer indices. Keep index 0 distinct from layer id "0".
  const isMap = tooltips instanceof Map
  if ((isMap ? tooltips.size : Object.keys(tooltips).length) === 0) return getTooltipDefault

  const template = isMap ? {
    html: tooltips.get("html"), text: tooltips.get("text"), style: tooltips.get("style"),
  } : tooltips
  const perLayer = typeof template.html !== "string" && typeof template.text !== "string"
  const layerTooltips = new Map()
  if (perLayer) {
    for (const [i, layer] of (layers ?? []).entries()) {
      const id = layer?.id
      if (isMap) {
        layerTooltips.set(id, tooltips.has(id) ? tooltips.get(id) : tooltips.get(i))
      } else if (Object.hasOwn(tooltips, id)) {
        layerTooltips.set(id, tooltips[id])
      }
    }
  }

  return (pickedInfo) => {
    if (!pickedInfo.picked) return null

    const tooltip = perLayer ? layerTooltips.get(pickedInfo.layer.id) : template
    if (!tooltip) return null
    if (tooltip === true) return getTooltipDefault(pickedInfo)

    const style = tooltip.style || DEFAULT_STYLE
    if (typeof tooltip.html === "string") {
      return {style, html: substituteIn(tooltip.html, pickedInfo.object)}
    }
    if (typeof tooltip.text === "string") {
      return {style, text: substituteIn(tooltip.text, pickedInfo.object)}
    }
    return null
  }
}
