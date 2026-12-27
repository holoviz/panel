# Deploy a Dashboard

Let's take your dashboard to the next level and get it into the hands of your users. We'll deploy it to [Hugging Face Spaces](https://huggingface.co/spaces?sort=trending&search=panel) to make it easily accessible.

## Prerequisites

Before we begin, ensure that you've signed up for [Hugging Face](https://huggingface.co/) and logged into your account. If not, simply click the "Sign Up" button on the [Hugging Face](https://huggingface.co/spaces?sort=trending&search=panel) page and follow the instructions to create your account.

## Clone the Project

First things first, let's clone the project:

1. Open [panel-Org/build_dashboard](https://huggingface.co/spaces/panel-Org/build_dashboard).
2. Click the three vertical dots, then select "Duplicate this Space".

[![Duplicate Space](../../_static/images/hugging_face_spaces_duplicate.png)](https://huggingface.co/spaces/panel-Org/build_dashboard)

A new form will pop up. Change the "Visibility" to "Public" if you want to share it with the world.

![Duplicate Space Form](../../_static/images/hugging_face_spaces_duplicate_form.png)

Now, click "Duplicate Space".

Hugging Face will now start building your image, which should take less than a minute.

Once done, you'll have your own copy of the dashboard running.

## Check the Files

Let's take a quick look at the files tab:

[![Files Tab](../../_static/images/hugging_face_spaces_files.png)](https://huggingface.co/spaces/Panel-Org/build_dashboard/tree/main)

The "Files Tab" makes it incredibly easy to update your project:

- **+ Add File**: Use this option to add or update files via drag and drop.
- **File**: Click on any file and then hit "Edit" to make changes. Remember to "Commit changes" when you're done.

### Check the Dockerfile

Take a look at the `Dockerfile`. It should look like this:

```dockerfile
FROM python:3.13-slim

WORKDIR /code

COPY ./requirements.txt /code/requirements.txt
RUN python3 -m pip install --no-cache-dir --upgrade pip
RUN python3 -m pip install --no-cache-dir --upgrade -r /code/requirements.txt

COPY . .

RUN mkdir /.cache
RUN chmod 777 /.cache

CMD panel serve /code/app.py --address 0.0.0.0 --port 7860 --allow-websocket-origin "$SPACE_HOST" --num-procs 2 --num-threads 0 --index app
```

If your copy still passes `"--allow-websocket-origin", "*"`, replace its `CMD` line with the one above.

:::{note}
Here's a breakdown of the `Dockerfile`:

- `FROM python:3.13-slim`: Starts from a small Python 3.13 image.
- `WORKDIR /code`: Executes commands from the `/code` folder.
- `pip install ...`: Installs the requirements.
- `COPY . .`: Copies the repository files to the current `WORKDIR`.
- `RUN mkdir /.cache` and `chmod 777 /.cache`: Creates a cache folder the app can write to, since Spaces run the container as a different user.
- `CMD ...`: Runs the specified command when the Docker container starts. It is written without the `[...]` list syntax so that the shell fills in `$SPACE_HOST`.
- `--address 0.0.0.0 --port 7860`: Serves the app at `http://0.0.0.0:7860/app`, the port Hugging Face expects.
- `--allow-websocket-origin "$SPACE_HOST"`: Hugging Face sets `SPACE_HOST` to the address of your Space, for example `your-name-build-dashboard.hf.space`. Only pages served from that address may open the websocket connection the app runs over.
- `--num-procs 2`: Starts 2 server processes to handle users in parallel.
- `--num-threads 0`: Uses threading to execute callbacks and bound functions concurrently.
- `--index app`: Also serves the app at `http://0.0.0.0:7860`.
:::

:::{warning}
Avoid `--allow-websocket-origin "*"`. It lets a page on any website connect to your app. Since Panel 1.11.2 a `*` entry also no longer vouches for any page, so a page that embeds your app with `autoload.js` gets a session without the user's cookies and headers, which breaks embedded apps that rely on them, for example with authentication. List the hosts your users visit instead, or a pattern such as `*.example.com`. See [Configure a reverse proxy](../../how_to/server/proxy.md) for more on serving behind another domain.
:::

## Delete Your Space

If your dashboard isn't intended for real usage, please consider deleting it to conserve resources.

Navigate to the "Settings" tab, scroll to the bottom of the page, and follow the instructions to "Delete this space".

![Delete Space](../../_static/images/hugging_face_spaces_delete.png)

## 🥳 Congrats: You're a Hero!

You've now acquired the basic skills required to build a wide range of Panel apps. You are now a "Panel Hero"!

Feel free to use the badge below on your blog, repository, or apps to showcase your achievement.

![Static Badge](https://img.shields.io/badge/Panel-Hero-blue)

```markdown
![Panel Hero](https://img.shields.io/badge/Panel-Hero-blue)
```

## Next Steps

The next recommended steps are to explore the basic apps on the [Basic Tutorials](index.md) page and start utilizing Panel for real projects.

When you're ready to tackle larger and more complex apps, dive into the [Intermediate Tutorials](../intermediate/index.md).

## References

### How-to

- [Configure the Server](../../how_to/server/index.md)
- [Deploy Panel Applications](../../how_to/deployment/index.md)
- [Enable Automatic Threading](../../how_to/concurrency/threading.md)

### Hugging Face Spaces

- [Andrew Huang](https://huggingface.co/ahuang11)
- [Awesome Panel](https://huggingface.co/awesome-panel)
- [Panel-Org](https://huggingface.co/Panel-Org)
- [Sophia Yang](https://huggingface.co/sophiamyang)
