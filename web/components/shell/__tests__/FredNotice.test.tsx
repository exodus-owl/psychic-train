import { renderToStaticMarkup } from "react-dom/server";
import { expect, it, vi } from "vitest";
import RootLayout from "@/app/layout";

vi.mock("@/components/shell/AppNav", () => ({ AppNav: () => null }));

it("shows the notice that the FRED API terms require, below the page itself", () => {
  const html = renderToStaticMarkup(RootLayout({ children: <p>the page</p> }));
  const notice =
    "This product uses the FRED® API but is not endorsed or certified by the Federal Reserve Bank of St. Louis.";
  expect(html).toContain(notice);
  expect(html.indexOf("the page")).toBeLessThan(html.indexOf(notice));
});
