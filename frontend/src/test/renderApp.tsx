import { render } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createMemoryRouter } from "react-router";
import { createQueryClient } from "../api/queryClient";
import { App } from "../App";
import { routes } from "../routes";

/** Renders the whole application at an address, with its real router and query client. */
export function renderApp(path: string) {
  const router = createMemoryRouter(routes, { initialEntries: [path] });
  const view = render(<App client={createQueryClient()} router={router} />);
  return {
    ...view,
    user: userEvent.setup(),
    address: () => router.state.location.pathname + router.state.location.search,
  };
}
