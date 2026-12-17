/**
 * Plays a Mario chime sound with the specified gain and duration.
 * @see {@link https://twitter.com/mbostock/status/1765222176641437859}
 */
function chime({ gain, duration }) {
  let c = new AudioContext();
  let g = c.createGain();
  let o = c.createOscillator();
  let of = o.frequency;
  g.connect(c.destination);
  g.gain.value = gain;
  g.gain.linearRampToValueAtTime(0, duration);
  o.connect(g);
  o.type = "square";
  of.setValueAtTime(988, 0);
  of.setValueAtTime(1319, 0.08);
  o.start();
  o.stop(duration);
}

function createCanvas(model) {
  let size = () => `${model.get('size')}px`;
  let canvas = document.createElement("canvas");
  canvas.width = 16;
  canvas.height = 16;
  canvas.style.width = size();
  canvas.style.height = size();
  return canvas;
}

function drawImageData(canvas, pixelData) {
  const flattenedData = pixelData.flat(2);
  const imageDataArray = new Uint8ClampedArray(flattenedData);
  const imgData = new ImageData(imageDataArray, 16, 16);

  let ctx = canvas.getContext("2d");
  ctx.imageSmoothingEnabled = false;
  ctx.putImageData(imgData, 0, 0);
}

function addClickListener(canvas, model) {
  canvas.addEventListener("click", () => {
    chime({
      gain: model.get('gain'),
      duration: model.get('duration'),
    });
    if (model.get('animate')) {
      canvas.style.animation = "none";
      setTimeout(() => {
        canvas.style.animation = "ipymario-bounce 0.2s";
      }, 10);
    }
  });
}

function addResizeWatcher(canvas, model) {
  model.on('change:size', () => {
    let size = () => `${model.get('size')}px`;
    canvas.style.width = size();
    canvas.style.height = size();
  });
}

function render({ model, el }) {
  let canvas = createCanvas(model);
  drawImageData(canvas, model.get('_box'));
  addClickListener(canvas, model);
  addResizeWatcher(canvas, model);

  el.classList.add("ipymario");
  el.appendChild(canvas)
}
export default {render};
