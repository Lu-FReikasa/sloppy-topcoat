import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { BlockEditor, parallelValue } from "./BlockEditor";
import type { Program } from "./edit";

const PROGRAM = {
  inputs: { questions: "texts" },
  stack: [
    {
      b: "for_each",
      in: "questions",
      as: "q",
      max_parallel: "places",
      stack: [{ b: "set", value: "{{q}}", out: "a" }],
    },
  ],
} as unknown as Program;

describe("max_parallel", () => {
  it("stores digits as a number and a word as it is", () => {
    expect(parallelValue("3")).toBe(3);
    expect(parallelValue(" 12 ")).toBe(12);
    expect(parallelValue("places")).toBe("places");
    expect(parallelValue("")).toBeUndefined();
  });

  it("is a field of a for_each block, and a typed digit goes to the program as a number", () => {
    const onFields = vi.fn();
    render(
      <BlockEditor
        program={PROGRAM}
        catalogue={null}
        onStructure={() => true}
        onFields={onFields}
        onRefuse={() => {}}
      />,
    );
    fireEvent.click(screen.getByTestId("block-for_each"));
    const field = within(screen.getByTestId("block-fields")).getByLabelText(
      "Höchstens gleichzeitig",
    ) as HTMLInputElement;
    expect(field.value).toBe("places");
    fireEvent.change(field, { target: { value: "4" } });
    const next = onFields.mock.calls.at(-1)?.[0] as { stack: Record<string, unknown>[] };
    expect(next.stack[0]?.max_parallel).toBe(4);
  });

  it("stays a number field in a parallel block, which takes no places", () => {
    const program = {
      inputs: { q: "text" },
      stack: [
        {
          b: "parallel",
          max_parallel: 2,
          lanes: [[{ b: "set", value: "{{q}}", out: "a" }], [{ b: "set", value: "{{q}}", out: "c" }]],
        },
      ],
    } as unknown as Program;
    render(
      <BlockEditor
        program={program}
        catalogue={null}
        onStructure={() => true}
        onFields={() => {}}
        onRefuse={() => {}}
      />,
    );
    fireEvent.click(screen.getByTestId("block-parallel"));
    const field = within(screen.getByTestId("block-fields")).getByLabelText(
      "Höchstens gleichzeitig",
    ) as HTMLInputElement;
    expect(field.type).toBe("number");
    expect(field.getAttribute("list")).toBeNull();
  });
});

describe("gathering in a for_each", () => {
  it("offers what the loop writes to collect, a list name and the append switch", () => {
    const onFields = vi.fn();
    render(
      <BlockEditor
        program={PROGRAM}
        catalogue={null}
        onStructure={() => true}
        onFields={onFields}
        onRefuse={() => {}}
      />,
    );
    fireEvent.click(screen.getByTestId("block-for_each"));
    const fields = within(screen.getByTestId("block-fields"));
    const collect = fields.getByLabelText("Sammelt nach jeder Runde") as HTMLSelectElement;
    expect([...collect.options].map((o) => o.value)).toEqual(["", "a"]);
    fireEvent.change(collect, { target: { value: "a" } });
    expect((onFields.mock.calls.at(-1)?.[0] as { stack: Record<string, unknown>[] }).stack[0]?.collect).toBe("a");
    fireEvent.change(fields.getByLabelText("In die Liste"), { target: { value: "all" } });
    expect((onFields.mock.calls.at(-1)?.[0] as { stack: Record<string, unknown>[] }).stack[0]?.into).toBe("all");
    fireEvent.click(fields.getByLabelText("Hängt an die vorhandene Liste an"));
    expect((onFields.mock.calls.at(-1)?.[0] as { stack: Record<string, unknown>[] }).stack[0]?.append).toBe(true);
  });

  it("offers only the texts the loop writes to collect, not a verdict", () => {
    const program = {
      inputs: { questions: "texts" },
      stack: [
        {
          b: "for_each",
          in: "questions",
          as: "q",
          stack: [
            { b: "set", value: "{{q}}", out: "a" },
            { b: "check", in: "a", out: "v" },
          ],
        },
      ],
    } as unknown as Program;
    render(
      <BlockEditor
        program={program}
        catalogue={null}
        onStructure={() => true}
        onFields={() => {}}
        onRefuse={() => {}}
      />,
    );
    fireEvent.click(screen.getByTestId("block-for_each"));
    const collect = within(screen.getByTestId("block-fields")).getByLabelText(
      "Sammelt nach jeder Runde",
    ) as HTMLSelectElement;
    expect([...collect.options].map((o) => o.value)).toEqual(["", "a"]);
  });
});

describe("what an ask answers with", () => {
  it("offers text or a list of texts, under its own label (#689)", () => {
    const onFields = vi.fn();
    const program = {
      inputs: { q: "text" },
      stack: [{ b: "ask", prompt: "{{q}}", out: "items" }],
    } as unknown as Program;
    render(
      <BlockEditor
        program={program}
        catalogue={null}
        onStructure={() => true}
        onFields={onFields}
        onRefuse={() => {}}
      />,
    );
    fireEvent.click(screen.getByTestId("block-ask"));
    const as = within(screen.getByTestId("block-fields")).getByLabelText("Antwortet als") as HTMLSelectElement;
    expect([...as.options].map((o) => o.value)).toEqual(["", "text", "texts"]);
    fireEvent.change(as, { target: { value: "texts" } });
    expect((onFields.mock.calls.at(-1)?.[0] as { stack: Record<string, unknown>[] }).stack[0]?.as).toBe("texts");
  });
});
