// A lit torus that turns, drawn with characters: in an empty chat, and on the empty desktop of the
// ASCII theme.

const SHADES = ".,-~:;=!*#$@";
export const TORUS = { cols: 34, rows: 16, frames: 26 } as const;

/** One picture of a lit, turning torus (the idea of Andy Sloane's donut.c, written anew): points on
 *  the surface are turned, projected, and the nearest one of each cell gives its shade. */
export function torusFrame(turn: number): string[] {
  const { cols, rows } = TORUS;
  const cells = Array.from({ length: rows }, () => Array<string>(cols).fill(" "));
  const depth = Array.from({ length: rows }, () => Array<number>(cols).fill(0));
  const [sa, ca, sb, cb] = [Math.sin(turn), Math.cos(turn), Math.sin(turn), Math.cos(turn)];
  const TUBE = 48;
  const RING = 110;
  for (let j = 0; j < TUBE; j += 1) {
    const [st, ct] = [Math.sin((j / TUBE) * 2 * Math.PI), Math.cos((j / TUBE) * 2 * Math.PI)];
    for (let i = 0; i < RING; i += 1) {
      const [sp, cp] = [Math.sin((i / RING) * 2 * Math.PI), Math.cos((i / RING) * 2 * Math.PI)];
      const ring = ct + 2;
      const near = 1 / (sp * ring * sa + st * ca + 5);
      const lift = sp * ring * ca - st * sa;
      const x = Math.floor(cols / 2 + cols * 0.62 * near * (cp * ring * cb - lift * sb));
      const y = Math.floor(rows / 2 + rows * 0.65 * near * (cp * ring * sb + lift * cb));
      if (x < 0 || x >= cols || y < 0 || y >= rows || near <= depth[y]![x]!) continue;
      const light = (st * sa - sp * ct * ca) * cb - sp * ct * sa - st * ca - cp * ct * sb;
      depth[y]![x] = near;
      cells[y]![x] = SHADES[Math.max(0, Math.min(SHADES.length - 1, Math.floor(light * 8)))]!;
    }
  }
  return cells.map((row) => row.join(""));
}
