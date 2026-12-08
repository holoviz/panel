# Intermediate Tutorials

Welcome to the Intermediate Tutorials!

Ready to take your Panel skills to the next level? Dive into these tutorials to explore advanced features, best practices, and techniques for building robust and scalable apps with Panel. Whether you're aiming for better code organization, improved performance, or exploring additional topics, we've got you covered!

## Prerequisites

Before delving into the intermediate tutorials, ensure you have a solid understanding of Panel basics. If not, refer to our [Basic Tutorial](../basic/index.md) to get started.

Please execute the following command to install the dependencies required by the intermediate tutorials:

::::{tab-set}

:::{tab-item} pip
:sync: pip

```bash
pip install altair hvplot numpy pandas panel pytest watchfiles
```

:::

:::{tab-item} conda
:sync: conda

```bash
conda install -y -c conda-forge altair hvplot numpy pandas panel pytest watchfiles
```

:::

::::

:::{important}
Is Panel installed together with JupyterLab/Jupyter Notebook in your working environment? If not, you need to make sure that `panel` is also installed in the same environment as JupyterLab/Jupyter Notebook (`pip install panel` or `conda install panel`).
:::

## Mastering Intermediate Panel Techniques

Ready to transition from being a *basic* to an *intermediate* Panel user? Let's uncover techniques for constructing reusable components and structuring your projects with maintainability in mind:

- **[Reactive Parameters](parameters.md):** Discover why Panel is built on top of Reactive Parameters and how to effectively utilize them.
- **[Create Reusable Components](reusable_components.md):** Develop reusable Panel components using the Viewer class.
- **[Advanced Interactivity](interactivity.md):** Harness the power of Parameters and parameter dependencies to infuse interactivity.
- **[Structuring with DataStore](structure_data_store.md):** Employ the DataStore pattern to organize larger applications efficiently.

## Enhancing Performance

Supercharge your app's performance through asynchronous programming, threaded operations, and efficient task scheduling:

- **[Async and Concurrency](async_concurrency.md):** Keep every session responsive with `async` callbacks, threads, progressive results and scheduled tasks.

The how-to guides go into more detail:

- **[Schedule Tasks](../../how_to/callbacks/index.md):** Leverage functionalities such as `pn.state.onload`, `pn.state.schedule_task`, `pn.state.add_periodic_callback`, `pn.state.on_session_created`, `pn.state.on_session_destroyed`, `async` generators, and `pn.state.execute`.
- **[Concurrent Execution](../../how_to/concurrency/index.md):** Unleash the full potential of Panel by embracing threads and async operations to execute tasks concurrently.

## Exploring Additional Topics

Embark on a deeper exploration of supplementary topics to further hone your Panel development prowess:

- **[Efficient Development in Editors](develop_editor.md):** Streamline the debugging process within your preferred editor environment.
- **[Serving Panel Apps](serve.md):** Serve multi-page apps effortlessly while customizing the Panel server to suit your needs.
- **[Advanced Layouts](advanced_layouts.md):** Attain responsive sizing with ease using FlexBox and media queries.

## Projects

Now that you've mastered the more advanced concepts of Panel, it's time to put your skills to the test:

- **[Create a Form](create_form.md):** Create a form to sign up for a news letter.
- **[Create a Todo App](build_todo.md):** Create a Todo App using a class based approach.
- **[Test a Todo App](test_todo.md):** Learn how to test a class based Panel app.
- **[Build a Multi-Page App](build_multipage_app.md):** Give every page of a wind turbine explorer its own URL that can be bookmarked, reloaded and navigated with the Back and Forward buttons.
- **[Build a Server Video Stream](build_server_video_stream.md):** Utilize threading to set up a video stream from a camera connected to a server without blocking the UI.
- **[Build a Streaming LLM Chat App](build_llm_chat.md):** Build a chat that streams answers about the wind turbine dataset, remembers the conversation and can be stopped.
- **[Add Authentication](add_authentication.md):** Put an app behind a login and show each user only what they may see.
- **[Deploy Your App](deploy_your_app.md):** Serve an app in production, with Docker, on Hugging Face Spaces, in the browser with Pyodide and from FastAPI.

```{toctree}
:titlesonly:
:hidden:
:maxdepth: 2

parameters
reusable_components
interactivity
structure_data_store
develop_editor
serve
advanced_layouts
create_form
build_todo
test_todo
build_multipage_app
build_server_video_stream
async_concurrency
build_llm_chat
add_authentication
deploy_your_app
```
