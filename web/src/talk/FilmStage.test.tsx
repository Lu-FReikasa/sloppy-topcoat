import { render } from "@testing-library/react";
import { expect, it } from "vitest";
import { FilmStage, filmOf } from "./FilmStage";

it("shows the named scene alone, with the time one picture stands", () => {
  expect(filmOf("?film=tesseract&film=../x")).toEqual(["tesseract"]);
  const { container } = render(<FilmStage names={["cube", "nothing"]} />);
  expect(container.querySelector('[data-film="cube"]')?.getAttribute("data-ms")).toBe("110");
  expect(container.querySelector('[data-film="cube"] pre')).not.toBeNull();
  expect(container.querySelector('[data-film="nothing"] pre')).toBeNull();
});
