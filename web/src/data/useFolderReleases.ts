/**
 * The person's live folder releases (D137), kept live by the stream: the hub publishes
 * `folder_release` when one is made, bound, ended or revoked, only to its owner. See `useResource.ts`.
 */
import type { ApiClient } from "../api/client";
import type { FolderRelease } from "../types";
import type { HubEvents } from "./hubEvents";
import { useResource, type Resource } from "./useResource";

/** The stream event the hub sends for every change of a release. */
export const FOLDER_RELEASE_EVENT = "folder_release";

const live = { events: [FOLDER_RELEASE_EVENT] } as const;

export function useFolderReleases(
  api: ApiClient,
  events?: HubEvents,
): Resource<FolderRelease[]> {
  return useResource(
    "folder-releases",
    () => api.listFolderReleases().then((r) => r.releases),
    { live, events },
  );
}
