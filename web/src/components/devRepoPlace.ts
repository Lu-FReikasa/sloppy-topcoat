import type { DevRepo } from "../types";

/** The repository the workshop works on for this one: an external repository that has a local clone
 *  is read and changed in the clone (D76). The same choice as `DevRepoStore.workshop_row` of the
 *  hub: with several clones, the first of the list, which the hub sorts by name. */
export function workshopRepo(repo: DevRepo, all: DevRepo[]): DevRepo {
  if (repo.kind === "local") return repo;
  return (
    all.find((r) => r.kind === "local" && r.upstream_id === repo.id) ?? repo
  );
}
