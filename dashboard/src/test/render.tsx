import { render } from "@testing-library/react";
import { MemoryRouter, useLocation } from "react-router-dom";

import { App } from "../App";
import type { Backend } from "../backend";

function Where() {
  return <output data-testid="where">{useLocation().pathname}</output>;
}

/** The whole app at `path`, with the current address shown for the assertions. */
export function renderApp(backend: Backend, path = "/") {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <App backend={backend} />
      <Where />
    </MemoryRouter>,
  );
}
