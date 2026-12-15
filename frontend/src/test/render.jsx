import { render } from "@testing-library/react";
import { MemoryRouter, useLocation } from "react-router-dom";
import App from "../App.jsx";

function Probe() {
  const l = useLocation();
  return <div data-testid="location">{l.pathname + l.search}</div>;
}

export function renderApp(path = "/login") {
  return render(<MemoryRouter initialEntries={[path]}><App /><Probe /></MemoryRouter>);
}
