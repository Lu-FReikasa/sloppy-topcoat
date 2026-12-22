/** One cable or Wi-Fi link: `to` is the switch or access point it goes to. */
export interface InfraLink {
  to: string;
  port: number | null;
  wireless: boolean;
  ssid: string | null;
  speed_mbit: number | null;
  profile: string | null;
  native_vlan: number | null;
  tagged_vlans: number[];
}

export interface InfraEntry {
  id: string;
  kind: "switch" | "ap" | "gateway" | "controller" | "host" | "vm" | "container" | "client";
  /** Empty for a host the map only concluded from the virtual machines at a port. */
  name: string;
  online: boolean | null;
  host: string | null;
  /** The kind or the host is the map's own conclusion. */
  inferred: boolean;
  model: string | null;
  macs: string[];
  ips: string[];
  vlans: number[];
  links: InfraLink[];
  nodes: string[];
  machine: string | null;
}

export interface InfraNetwork {
  vlan: number;
  name: string | null;
  /** Estimated from the addresses seen in the VLAN. */
  subnet: string | null;
}

export interface InfraSource {
  node: string;
  part: string;
  capability: string;
  state: string;
  error: string | null;
  read_at: string | null;
  age_seconds: number | null;
  truncated: boolean;
  notes: string[];
}

/** What hangs where (hub GET /api/infra-map, D154). */
export interface InfraMapView {
  entries: InfraEntry[];
  networks: InfraNetwork[];
  warnings: { code: string; entry: string; name: string; other: string | null }[];
  sources: InfraSource[];
}
