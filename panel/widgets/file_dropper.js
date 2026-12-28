import {create, registerPlugin} from "filepond"
import validateSize from "filepond-plugin-file-validate-size"
import validateType from "filepond-plugin-file-validate-type"
import imagePreview from "filepond-plugin-image-preview"
import pdfPreview from "filepond-plugin-pdf-preview"

// The PDF plugin declares allowPdfPreview but never checks it or releases its blob URL.
function pdfPreviewPlugin(api) {
  return pdfPreview({
    ...api,
    addFilter(name, filter) {
      api.addFilter(name, context => {
        if (!context.is("file") || !context.query("GET_ALLOW_PDF_PREVIEW")) return
        filter(context)
        context.view.registerDestroyer(({root}) => {
          const url = root.element.querySelector(".filepond--pdf-preview object")?.data
          if (url) URL.revokeObjectURL(url.split("#")[0])
        })
      })
    },
  })
}

registerPlugin(validateType, validateSize, imagePreview, pdfPreviewPlugin)

// FilePond validates MIME types, not extensions.
const EXTENSION_TO_MIME_TYPE = {
  // Images
  ".png": "image/png",
  ".jpg": "image/jpeg",
  ".jpeg": "image/jpeg",
  ".gif": "image/gif",
  ".svg": "image/svg+xml",
  ".webp": "image/webp",
  ".bmp": "image/bmp",
  ".ico": "image/x-icon",
  ".tiff": "image/tiff",
  ".tif": "image/tiff",
  ".avif": "image/avif",

  // Video
  ".mp4": "video/mp4",
  ".webm": "video/webm",
  ".mov": "video/quicktime",
  ".mkv": "video/x-matroska",
  ".avi": "video/x-msvideo",
  ".wmv": "video/x-ms-wmv",
  ".flv": "video/x-flv",

  // Audio
  ".mp3": "audio/mpeg",
  ".wav": "audio/wav",
  ".ogg": "audio/ogg",
  ".oga": "audio/ogg",
  ".m4a": "audio/mp4",
  ".aac": "audio/aac",
  ".flac": "audio/flac",

  // Text / documents
  ".txt": "text/plain",
  ".md": "text/markdown",
  ".rtf": "application/rtf",
  ".pdf": "application/pdf",

  // Structured data (browser-compatible)
  ".json": "application/json",
  ".xml": "text/xml",
  ".csv": "text/csv",
  ".tsv": "text/tab-separated-values",
  ".yaml": "text/yaml",
  ".yml": "text/yaml",

  // Web / code
  ".html": "text/html",
  ".htm": "text/html",
  ".css": "text/css",
  ".js": "text/javascript",
  ".mjs": "text/javascript",
  ".ts": "application/typescript",
  ".jsx": "text/jsx",
  ".tsx": "text/tsx",
  ".wasm": "application/wasm",

  // Office documents
  ".doc": "application/msword",
  ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
  ".xls": "application/vnd.ms-excel",
  ".xlsb": "application/vnd.ms-excel.sheet.binary.macroenabled.12",
  ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
  ".ppt": "application/vnd.ms-powerpoint",
  ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
  ".odt": "application/vnd.oasis.opendocument.text",
  ".ods": "application/vnd.oasis.opendocument.spreadsheet",
  ".odp": "application/vnd.oasis.opendocument.presentation",

  // Archives
  ".zip": "application/zip",
  ".tar": "application/x-tar",
  ".gz": "application/gzip",
  ".tgz": "application/gzip",
  ".bz2": "application/x-bzip2",
  ".xz": "application/x-xz",
  ".7z": "application/x-7z-compressed",
  ".rar": "application/vnd.rar",

  // Fonts
  ".ttf": "font/ttf",
  ".otf": "font/otf",
  ".woff": "font/woff",
  ".woff2": "font/woff2",

  // Executables / binaries
  ".exe": "application/vnd.microsoft.portable-executable",
  ".dll": "application/vnd.microsoft.portable-executable",
  ".bin": "application/octet-stream",
  ".dmg": "application/x-apple-diskimage",
  ".pkg": "application/octet-stream",
  ".deb": "application/vnd.debian.binary-package",
  ".rpm": "application/x-rpm",

  // Columnar / big data
  ".parquet": "application/octet-stream",
  ".arrow": "application/octet-stream",
  ".feather": "application/octet-stream",
  ".orc": "application/octet-stream",

  // Scientific / numerical
  ".npy": "application/octet-stream",
  ".npz": "application/octet-stream",
  ".mat": "application/octet-stream",
  ".h5": "application/octet-stream",
  ".hdf5": "application/octet-stream",
  ".zarr": "application/octet-stream",

  // R ecosystem
  ".rds": "application/octet-stream",
  ".rda": "application/octet-stream",
  ".rdata": "application/octet-stream",

  // Notebooks
  ".ipynb": "application/json",

  // ML models / artifacts
  ".pkl": "application/octet-stream",
  ".pickle": "application/octet-stream",
  ".joblib": "application/octet-stream",
  ".onnx": "application/octet-stream",
  ".pt": "application/octet-stream",
  ".pth": "application/octet-stream",
  ".h5model": "application/octet-stream",

  // Vector
  ".shp": "application/octet-stream",
  ".shx": "application/octet-stream",
  ".dbf": "application/octet-stream",
  ".geojson": "application/geo+json",
  ".gpkg": "application/octet-stream",

  // Raster
  ".geotiff": "image/tiff",
  ".asc": "text/plain",
}

function options(model) {
  return {
    acceptedFileTypes: model.accepted_filetypes.map(type => EXTENSION_TO_MIME_TYPE[type.toLowerCase()] ?? type),
    allowImagePreview: model.previews.includes("image"),
    allowPdfPreview: model.previews.includes("pdf"),
    allowMultiple: model.multiple,
    disabled: model.disabled,
    maxFiles: model.max_files,
    maxFileSize: model.max_file_size?.replace(/\s/g, "") ?? null,
    maxTotalFileSize: model.max_total_file_size?.replace(/\s/g, "") ?? null,
    stylePanelLayout: model.layout,
  }
}

function readChunk(blob) {
  // nbclassic drops binary buffers passed through the JupyterLab comm signature.
  if (!window.Jupyter?.notebook) return blob.arrayBuffer()
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onerror = reject
    reader.onload = () => resolve(reader.result.split(",")[1])
    reader.readAsDataURL(blob)
  })
}

export function render({model, el}) {
  const label = document.createElement("label")
  el.classList.add("bk-input-group")
  el.append(label)
  const transfers = new Map()

  function process(_, file, metadata, load, error, progress, abort) {
    const id = Math.random().toString(36).slice(2)
    const name = file._relativePath || file.name
    const size = model.chunk_size
    const total = Math.max(1, Math.ceil(file.size / size))
    const transfer = {file, cancel, resolve: null}
    transfers.set(id, transfer)

    function cancel() {
      if (!transfers.delete(id)) return
      model.send_msg({id, name, remove: true})
      transfer.resolve?.()
      abort()
    }

    async function upload() {
      for (let chunk = 1; chunk <= total; chunk++) {
        const end = Math.min(chunk * size, file.size)
        const data = await readChunk(file.slice((chunk - 1) * size, end))
        if (!transfers.has(id)) return
        // Bound each file to one outstanding chunk, even with a slow server.
        const failure = await new Promise(resolve => {
          transfer.resolve = resolve
          model.send_msg({id, name, type: file.type, chunk, total_chunks: total, data})
        })
        if (!transfers.has(id)) return
        if (failure) {
          transfers.delete(id)
          error(failure)
          return
        }
        progress(true, end, file.size)
      }
      transfers.delete(id)
      load(JSON.stringify({id, name}))
    }

    upload().catch(() => {
      if (!transfers.delete(id)) return
      model.send_msg({id, name, remove: true})
      error("Upload failed.")
    })
    return {abort: cancel}
  }

  const pond = create({
    ...options(model),
    className: "bk-input",
    oninit: updateLabel,
    onremovefile(_, item) {
      // Replacing a file in single-file mode can skip FilePond's abort callback.
      for (const transfer of transfers.values()) {
        if (transfer.file === item.file) transfer.cancel()
      }
      if (item.serverId) model.send_msg({...JSON.parse(item.serverId), remove: true})
    },
    credits: false,
    labelIdle: 'Drag & Drop your files or <span role="button" class="filepond--label-action">Browse</span>',
    server: {
      process,
      fetch: null,
      revert(reference, load) {
        model.send_msg({...JSON.parse(reference), remove: true})
        load()
      },
    },
  })
  el.append(pond.element)

  function updateLabel() {
    label.textContent = model.title
    label.hidden = !model.title
    // FilePond creates the file input asynchronously when enabled.
    const dropLabel = pond.element.querySelector(".filepond--drop-label label")
    if (!dropLabel) return
    label.htmlFor = dropLabel.htmlFor
    label.id = dropLabel.id + "-title"
    const browse = dropLabel.querySelector(".filepond--label-action")
    if (!browse) return
    browse.id = dropLabel.id + "-browse"
    if (model.title) browse.setAttribute("aria-labelledby", browse.id + " " + label.id)
    else browse.removeAttribute("aria-labelledby")
    browse.tabIndex = model.disabled ? -1 : 0
    browse.setAttribute("aria-disabled", model.disabled)
  }
  updateLabel()
  model.on("title", updateLabel)
  model.on([
    "accepted_filetypes", "disabled", "layout", "max_file_size", "max_files",
    "max_total_file_size", "multiple", "previews",
  ], () => {
    pond.setOptions(options(model))
    updateLabel()
  })
  model.on("msg:custom", message => {
    if (message.clear) {
      for (const transfer of transfers.values()) transfer.cancel()
      pond.removeFiles()
    } else {
      transfers.get(message.id)?.resolve(message.error)
    }
  })
  model.on("remove", () => {
    for (const transfer of transfers.values()) transfer.cancel()
    pond.destroy()
  })
}
