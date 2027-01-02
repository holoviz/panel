import vtkBoundingBox from "@kitware/vtk.js/Common/DataModel/BoundingBox"
import vtkPiecewiseFunction from "@kitware/vtk.js/Common/DataModel/PiecewiseFunction"
import vtkVolumeController from "@kitware/vtk.js/Interaction/UI/VolumeController"
import vtkColorTransferFunction from "@kitware/vtk.js/Rendering/Core/ColorTransferFunction"
import vtkColorMaps from "@kitware/vtk.js/Rendering/Core/ColorTransferFunction/ColorMaps"
import vtkImageMapper from "@kitware/vtk.js/Rendering/Core/ImageMapper"
import vtkImageSlice from "@kitware/vtk.js/Rendering/Core/ImageSlice"
import vtkVolume from "@kitware/vtk.js/Rendering/Core/Volume"
import vtkVolumeMapper from "@kitware/vtk.js/Rendering/Core/VolumeMapper"
import vtkFullScreenRenderWindow from "@kitware/vtk.js/Rendering/Misc/FullScreenRenderWindow"

import {VTKBaseView, adoptInjectedStyles, data2VTKImageData, hexToRGB, vtkLutToMapper} from "./vtk_base.js"

class VTKVolumeView extends VTKBaseView {
  constructor(props) {
    super(props)
    this._controllerWidget = null
    this._vtk_image_data = null
  }

  connect_signals() {
    super.connect_signals()
    const {model} = this
    const render = () => this._vtk_render()

    model.on("_volume_data", () => this.rebuild())
    model.on("colormap", () => {
      const selector = this.colormap_selector
      if (selector && selector.value !== model.colormap) {
        selector.value = model.colormap
        selector.dispatchEvent(new Event("change"))
      }
    })
    model.on("shadow", () => {
      const selector = this.shadow_selector
      if (selector) {
        selector.value = model.shadow ? "1" : "0"
        selector.dispatchEvent(new Event("change"))
      }
    })
    model.on("sampling", () => {
      const slider = this.sampling_slider
      if (slider) {
        slider.value = model.sampling.toFixed(2)
        slider.dispatchEvent(new Event("input"))
      }
    })
    model.on("edge_gradient", () => {
      const slider = this.edge_gradient_slider
      if (slider) {
        slider.value = model.edge_gradient.toFixed(2)
        slider.dispatchEvent(new Event("input"))
      }
    })
    model.on("rescale", () => {
      this._controllerWidget?.setRescaleColorMap(model.rescale)
      render()
    })
    model.on("ambient", () => {
      this.volume?.getProperty().setAmbient(model.ambient)
      render()
    })
    model.on("diffuse", () => {
      this.volume?.getProperty().setDiffuse(model.diffuse)
      render()
    })
    model.on("specular", () => {
      this.volume?.getProperty().setSpecular(model.specular)
      render()
    })
    model.on("specular_power", () => {
      this.volume?.getProperty().setSpecularPower(model.specular_power)
      render()
    })
    model.on("display_volume", () => {
      this._set_volume_visibility(model.display_volume)
      render()
    })
    model.on("display_slices", () => {
      this._set_slices_visibility(model.display_slices)
      render()
    })
    model.on("slice_i", () => {
      this.image_actor_i?.getMapper().setISlice(model.slice_i)
      render()
    })
    model.on("slice_j", () => {
      this.image_actor_j?.getMapper().setJSlice(model.slice_j)
      render()
    })
    model.on("slice_k", () => {
      this.image_actor_k?.getMapper().setKSlice(model.slice_k)
      render()
    })
    model.on("render_background", () => {
      this._vtk_renwin?.getRenderer().setBackground(...hexToRGB(model.render_background))
      render()
    })
    model.on("interpolation", () => {
      this._set_interpolation(model.interpolation)
      render()
    })
    model.on("controller_expanded", () => {
      if (this._controllerWidget != null && this._controllerWidget.getExpanded() !== model.controller_expanded) {
        this._controllerWidget.setExpanded(model.controller_expanded)
      }
    })
    model.on("nan_opacity", () => {
      const actor = this.image_actor_i
      if (actor == null) {
        return
      }
      const scalar_opacity = actor.getProperty().getScalarOpacity()
      scalar_opacity.get(["nodes"]).nodes[0].y = model.nan_opacity
      scalar_opacity.modified()
      render()
    })
  }

  build() {
    super.build()
    if (this.model._volume_data == null) {
      return
    }
    this._create_orientation_widget()
    this._set_axes()
    this._vtk_renwin.getRenderer().resetCamera()
    if (this.model.camera && Object.keys(this.model.camera).length > 0) {
      this._set_camera_state()
    }
    this._get_camera_state()
    this._vtk_render()
  }

  teardown() {
    if (this._controllerWidget != null) {
      this._controllerWidget.getWidget().unbindMouseListeners()
      this._controllerWidget.setContainer(null)
      this._controllerWidget.delete()
      this._controllerWidget = null
    }
    this._lookup_subscription?.unsubscribe()
    this._vtk_image_data = null
    super.teardown()
  }

  init_vtk_renwin() {
    this._vtk_renwin = vtkFullScreenRenderWindow.newInstance({
      rootContainer: this.root,
      container: this._vtk_container,
    })
  }

  plot() {
    if (this.model._volume_data == null) {
      this._vtk_renwin.getRenderWindow().render()
      return
    }
    this._controllerWidget = vtkVolumeController.newInstance({
      size: [400, 150],
      rescaleColorMap: this.model.rescale,
    })
    this._plot_volume()
    this._plot_slices()
    const interactor = this._vtk_renwin.getInteractor()
    // The controller requests a render for each setting during setup.
    interactor.setEnableRender(false)
    this._controllerWidget.setupContent(
      this._vtk_renwin.getRenderWindow(), this.volume, true, this.model.shadow, this.model.colormap ?? undefined,
    )
    this._controllerWidget.setContainer(this.root)
    adoptInjectedStyles(this.host.style_root, "VolumeController-module")
    this._controllerWidget.setExpanded(this.model.controller_expanded)
    this._connect_js_controls()
    interactor.setEnableRender(true)
    interactor.setDesiredUpdateRate(45)

    const lookupTable = this.volume.getProperty().getRGBTransferFunction(0)
    const updateMapper = () => { this.model.mapper = vtkLutToMapper(lookupTable) }
    this._lookup_subscription = lookupTable.onModified(updateMapper)
    updateMapper()
    this._set_volume_visibility(this.model.display_volume)
    this._set_slices_visibility(this.model.display_slices)
    this._vtk_renwin.getRenderer().setBackground(...hexToRGB(this.model.render_background))
    this._set_interpolation(this.model.interpolation)
  }

  get vtk_image_data() {
    if (!this._vtk_image_data) {
      this._vtk_image_data = data2VTKImageData(this.model._volume_data)
    }
    return this._vtk_image_data
  }

  get volume() {
    return this._vtk_renwin?.getRenderer().getVolumes()[0]
  }

  get image_actor_i() {
    return this._vtk_renwin?.getRenderer().getActors()[0]
  }

  get image_actor_j() {
    return this._vtk_renwin?.getRenderer().getActors()[1]
  }

  get image_actor_k() {
    return this._vtk_renwin?.getRenderer().getActors()[2]
  }

  get shadow_selector() {
    return this.root.querySelector(".js-shadow")
  }

  get edge_gradient_slider() {
    return this.root.querySelector(".js-edge")
  }

  get sampling_slider() {
    return this.root.querySelector(".js-spacing")
  }

  get colormap_selector() {
    return this.root.querySelector(".js-color-preset")
  }

  _connect_js_controls() {
    const {model} = this
    const {el: controller_el} = this._controllerWidget.get("el")
    if (controller_el !== undefined) {
      const controller_button = controller_el.querySelector(".js-button")
      controller_button.addEventListener("click", () => {
        model.controller_expanded = this._controllerWidget.getExpanded()
      })
    }

    const colormap_selector = this.colormap_selector
    colormap_selector.addEventListener("change", () => {
      model.colormap = colormap_selector.value
    })
    if (!model.colormap) {
      model.colormap = colormap_selector.value
    }

    const shadow_selector = this.shadow_selector
    shadow_selector.addEventListener("change", () => {
      model.shadow = !!Number(shadow_selector.value)
    })

    const sampling_slider = this.sampling_slider
    sampling_slider.addEventListener("input", () => {
      const value = Number(sampling_slider.value)
      if (Math.abs(model.sampling - value) >= 5e-3) {
        model.sampling = value
      }
    })
    sampling_slider.value = model.sampling.toFixed(2)
    sampling_slider.dispatchEvent(new Event("input"))

    const edge_gradient_slider = this.edge_gradient_slider
    edge_gradient_slider.addEventListener("input", () => {
      const value = Number(edge_gradient_slider.value)
      if (Math.abs(model.edge_gradient - value) >= 5e-3) {
        model.edge_gradient = value
      }
    })
    edge_gradient_slider.value = model.edge_gradient.toFixed(2)
    edge_gradient_slider.dispatchEvent(new Event("input"))
  }

  _plot_slices() {
    const source = this._vtk_image_data
    const image_actor_i = vtkImageSlice.newInstance()
    const image_actor_j = vtkImageSlice.newInstance()
    const image_actor_k = vtkImageSlice.newInstance()

    const image_mapper_i = vtkImageMapper.newInstance()
    const image_mapper_j = vtkImageMapper.newInstance()
    const image_mapper_k = vtkImageMapper.newInstance()

    image_mapper_i.setInputData(source)
    image_mapper_i.setISlice(this.model.slice_i)
    image_actor_i.setMapper(image_mapper_i)

    image_mapper_j.setInputData(source)
    image_mapper_j.setJSlice(this.model.slice_j)
    image_actor_j.setMapper(image_mapper_j)

    image_mapper_k.setInputData(source)
    image_mapper_k.setKSlice(this.model.slice_k)
    image_actor_k.setMapper(image_mapper_k)

    const piecewiseFunction = vtkPiecewiseFunction.newInstance()
    const lookupTable = this.volume.getProperty().getRGBTransferFunction(0)
    const range = this.volume.getMapper().getInputData().getPointData().getScalars().getRange()
    piecewiseFunction.removeAllPoints()
    piecewiseFunction.addPoint(range[0] - 1, this.model.nan_opacity)
    piecewiseFunction.addPoint(range[0], 1)
    piecewiseFunction.addPoint(range[1], 1)

    const property = image_actor_i.getProperty()
    image_actor_j.setProperty(property)
    image_actor_k.setProperty(property)

    property.setRGBTransferFunction(lookupTable)
    property.setScalarOpacity(piecewiseFunction)

    const renderer = this._vtk_renwin.getRenderer()
    renderer.addActor(image_actor_i)
    renderer.addActor(image_actor_j)
    renderer.addActor(image_actor_k)
  }

  _plot_volume() {
    const source = this.vtk_image_data
    const actor = vtkVolume.newInstance()
    // Start at half resolution until vtk.js can measure the interaction frame rate.
    const mapper = vtkVolumeMapper.newInstance({initialInteractionScale: 4})

    actor.setMapper(mapper)
    mapper.setInputData(source)

    const dataArray = source.getPointData().getScalars() || source.getPointData().getArrays()[0]
    const dataRange = dataArray.getRange()

    const lookupTable = vtkColorTransferFunction.newInstance()
    if (this.model.colormap != null) {
      const preset = vtkColorMaps.getPresetByName(this.model.colormap)
      lookupTable.applyColorMap(preset)
    }
    const piecewiseFunction = vtkPiecewiseFunction.newInstance()
    const sampleDistance = 0.7 * Math.sqrt(
      source.getSpacing().map((v) => v * v).reduce((a, b) => a + b, 0),
    )
    mapper.setSampleDistance(sampleDistance)

    const property = actor.getProperty()
    property.setRGBTransferFunction(0, lookupTable)
    property.setScalarOpacity(0, piecewiseFunction)
    property.setInterpolationTypeToFastLinear()

    property.setScalarOpacityUnitDistance(
      0,
      vtkBoundingBox.getDiagonalLength(source.getBounds()) / Math.max(...source.getDimensions()),
    )
    property.setGradientOpacityMinimumValue(0, 0)
    property.setGradientOpacityMaximumValue(0, (dataRange[1] - dataRange[0]) * 0.05)
    property.setShade(this.model.shadow)
    property.setUseGradientOpacity(0, true)
    property.setGradientOpacityMinimumOpacity(0, 0.0)
    property.setGradientOpacityMaximumOpacity(0, 1.0)
    property.setAmbient(this.model.ambient)
    property.setDiffuse(this.model.diffuse)
    property.setSpecular(this.model.specular)
    property.setSpecularPower(this.model.specular_power)

    this._vtk_renwin.getRenderer().addVolume(actor)
  }

  _set_interpolation(interpolation) {
    const volume = this.volume
    const actor = this.image_actor_i
    if (volume == null || actor == null) {
      return
    }
    if (interpolation == "fast_linear") {
      volume.getProperty().setInterpolationTypeToFastLinear()
      actor.getProperty().setInterpolationTypeToLinear()
    } else if (interpolation == "linear") {
      volume.getProperty().setInterpolationTypeToLinear()
      actor.getProperty().setInterpolationTypeToLinear()
    } else {
      volume.getProperty().setInterpolationTypeToNearest()
      actor.getProperty().setInterpolationTypeToNearest()
    }
  }

  _set_slices_visibility(visibility) {
    for (const actor of [this.image_actor_i, this.image_actor_j, this.image_actor_k]) {
      actor?.setVisibility(visibility)
    }
  }

  _set_volume_visibility(visibility) {
    this.volume?.setVisibility(visibility)
  }
}

export function render(props) {
  new VTKVolumeView(props).render()
}
