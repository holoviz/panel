# Set up testing for an application

Use the guides below to test a Panel app. Start with the cheapest test and add more as the app grows:

1. **Smoke test** that the app script runs and renders without errors.
2. **Unit test** the logic of the app in plain Python, without a browser.
3. **UI test** that the app renders and responds correctly in a real browser, and take screenshots of it.
4. **Load test** that the app performs well when many users access it at once.

::::{grid} 1 2 2 3
:gutter: 1 1 1 2

:::{grid-item-card} {octicon}`flame;2.5em;sd-mr-1 sd-animate-grow50` Smoke test apps
:link: smoke
:link-type: doc

How to check that one or many app scripts run and render without errors.
:::

:::{grid-item-card} {octicon}`bug;2.5em;sd-mr-1 sd-animate-grow50` Test functionality and performance
:link: pytest
:link-type: doc

How to add unit and performance testing with Pytest.
:::

:::{grid-item-card} {octicon}`eye;2.5em;sd-mr-1 sd-animate-grow50` Test UI rendering
:link: uitests
:link-type: doc

How to test the rendered UI, check for browser errors and take screenshots with Pytest and Playwright.
:::

:::{grid-item-card} {octicon}`people;2.5em;sd-mr-1 sd-animate-grow50` Test operating capacity
:link: loadtests
:link-type: doc

How to test performance by simulating multiple users accessing an app concurrently.
:::

::::

```{toctree}
:titlesonly:
:hidden:
:maxdepth: 1

smoke
pytest
uitests
loadtests
```
