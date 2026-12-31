import { fireEvent, render, screen } from "@testing-library/react";
import { expect, it } from "vitest";
import { FixFilm } from "./FixFilm";

it("plays the pictures of a fix and steps through them by hand", async () => {
  const film = { state: "done", note: "", scenes: [{ scene: "tesseract", step_ms: 240, measure: {}, frames: ["QQ==", "Qg=="] }] };
  render(<FixFilm id="f" running={false} load={() => Promise.resolve(film)} />);
  const picture = (await screen.findByRole("img")) as HTMLImageElement;
  fireEvent.change(screen.getByRole("slider"), { target: { value: "1" } });
  expect(picture.src).toContain("Qg==");
});
