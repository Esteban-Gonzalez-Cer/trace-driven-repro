import { act, render } from "@testing-library/react";
import { MemoryRouter, useLocation, useNavigate, type NavigateFunction } from "react-router-dom";

import { App } from "../App";
import type { Backend } from "../backend";

let navigate: NavigateFunction | null = null;

function Where() {
  navigate = useNavigate();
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

/** Go to `path` inside the app rendered last, like following a link (the pages stay mounted). */
export async function go(path: string) {
  await act(async () => {
    await navigate!(path);
  });
}
