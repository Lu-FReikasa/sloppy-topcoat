// The film page (D158): the workshop browser opens "/?film=<scene>" to record a scene of the empty
// chat for the person who decides about a fix. It shows the scene alone, without a sign-in and
// without any text; which scene stands there, and how long a picture stands, is on the element.
import { IdleArt } from "./IdleArt";
import { SCENES } from "./idleScenes";

const NAME = /^[a-z][a-z0-9_-]{0,30}$/;

/** The scenes the address asks to film; none for every ordinary page. */
export function filmOf(search: string): string[] {
  return new URLSearchParams(search).getAll("film").filter((name) => NAME.test(name));
}

export function FilmStage({ names }: { names: string[] }) {
  return (
    <main>
      {names.map((name) => {
        const scene = SCENES.find((s) => s.name === name);
        return (
          <section key={name} data-film={name} data-ms={scene?.ms} style={{ display: "inline-block", padding: 8 }}>
            {scene && <IdleArt scene={scene} />}
          </section>
        );
      })}
    </main>
  );
}
