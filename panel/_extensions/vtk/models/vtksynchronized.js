import vtkOutlineFilter from "@kitware/vtk.js/Filters/General/OutlineFilter"
import vtkActor from "@kitware/vtk.js/Rendering/Core/Actor"
import vtkMapper from "@kitware/vtk.js/Rendering/Core/Mapper"
import vtkSynchronizableRenderWindow from "@kitware/vtk.js/Rendering/Misc/SynchronizableRenderWindow"

import {FullScreenRenderWindowSynchronized, VTKBaseView, macro} from "./vtk_base.js"

let CONTEXT_COUNTER = 0

class VTKSynchronizedView extends VTKBaseView {
  constructor(props) {
    super(props)
    this._renderable = false
    // Each view owns a synchronizer context, the instances it creates
    // can only be attached to a single render window.
    const name = `panel-vtk-${CONTEXT_COUNTER++}`
    this._synchronizer_context = vtkSynchronizableRenderWindow.getSynchronizerContext(name)
    this.model.on("remove", () => vtkSynchronizableRenderWindow.clearSynchronizerContext(name))
  }

  connect_signals() {
    super.connect_signals()
    const rebuild = macro.debounce(() => this.rebuild(), 20)
    this.model.on(["_arrays", "_scene"], rebuild)
    this.model.on("remove", rebuild.cancel)
    this.model.on("_one_time_reset", () => {
      if (this._vtk_renwin != null) {
        this._vtk_renwin.getRenderWindow().clearOneTimeUpdaters()
      }
    })
    this.model.on("_annotations", () => this._add_annotations())
  }

  _expose_model_api() {
    super._expose_model_api()
    const bk_model = this.view.model
    if (bk_model.outline == null) {
      // Used by JS callbacks to display the bounding box of a selected actor
      bk_model.outline = vtkOutlineFilter.newInstance()
      const mapper = vtkMapper.newInstance()
      mapper.setInputConnection(bk_model.outline.getOutputPort())
      bk_model.outline_actor = vtkActor.newInstance()
      bk_model.outline_actor.setMapper(mapper)
    }
  }

  // Actors can be looked up by the reference of the Python VTK object, the
  // id of a synchronized instance ends with its memory address.
  get_actors(ptr_ref) {
    let actors = this._vtk_renwin.getRenderer()?.getActors() ?? []
    if (ptr_ref) {
      actors = actors.filter((actor) => {
        const id_actor = this._synchronizer_context.getInstanceId(actor)
        return id_actor ? id_actor.slice(-16) == ptr_ref.slice(1, 17) : false
      })
    }
    return actors
  }

  init_vtk_renwin() {
    this._vtk_renwin = FullScreenRenderWindowSynchronized.newInstance({
      rootContainer: this.root,
      container: this._vtk_container,
      synchronizerContext: this._synchronizer_context,
    })
  }

  plot() {
    const scene = this.model._scene
    if (scene == null || scene.dependencies == null) {
      return
    }
    const renwin = this._vtk_renwin
    renwin.getRenderWindow().clearOneTimeUpdaters()
    this._sync_plot({...scene}, () => this._on_scene_ready(renwin)).then(() => {
      if (renwin === this._vtk_renwin) {
        this._set_camera_state()
        this._get_camera_state()
      }
    })
  }

  _on_scene_ready(renwin) {
    if (renwin !== this._vtk_renwin) {
      return
    }
    this._renderable = true
    this._camera_callbacks.push(
      renwin.getRenderer().getActiveCamera().onModified(() => this._vtk_render()),
    )
    if (!this._orientationWidget) {
      this._create_orientation_widget()
    }
    if (!this._axes) {
      this._set_axes()
    }
    this.after_layout()
    this._vtk_render()
  }

  _sync_plot(state, onSceneReady) {
    this._renderable = false
    this._unsubscribe_camera_cb()
    this._synchronizer_context.setFetchArrayFunction((hash) => {
      return Promise.resolve(this.model._arrays[hash])
    })
    const renderer = this._synchronizer_context.getInstance(state.dependencies[0].id)
    if (renderer && !this._vtk_renwin.getRenderer()) {
      this._vtk_renwin.getRenderWindow().addRenderer(renderer)
    }
    return this._vtk_renwin.getRenderWindow().synchronize(state).then(onSceneReady)
  }
}

export function render(props) {
  new VTKSynchronizedView(props).render()
}
