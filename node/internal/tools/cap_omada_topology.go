package tools

import (
	"context"
	"encoding/json"
	"fmt"
	"net/url"
	"strings"

	"topcoat/node/internal/providers/capability"
)

// omada.topology: how the site is cabled, for the hub's infrastructure map (D154). The paths and
// shapes below were read from a 5.15 controller on 2026-12-22; the capability itself is
// UNVERIFIED on real hardware. Only the topology is required: a controller that does not know one of
// the other paths still gives a map, and notes say what is missing.

const (
	omadaTopologySwitches = 20  // the most switches whose ports are read (one request each)
	omadaTopologyPorts    = 400 // the most ports listed
	omadaTopologyDevices  = 200
)

// omadaSpeeds are the controller's codes for a link's speed, in Mbit/s.
var omadaSpeeds = map[int]int{1: 10, 2: 100, 3: 1000, 4: 2500, 5: 10000, 6: 5000, 7: 25000, 8: 100000}

type omadaTopologyResult struct {
	Nodes []struct {
		Type        string `json:"type"`
		Name        string `json:"name"`
		MAC         string `json:"mac"`
		Model       string `json:"model"`
		ClientCount int    `json:"clientCount"`
		WiredUpLink struct {
			UpLinkPort struct {
				Port int `json:"port"`
			} `json:"upLinkPort"`
			LinkSpeed int `json:"linkSpeed"`
		} `json:"wiredUpLink"`
	} `json:"topologyNodes"`
	Edges []struct {
		Up   string `json:"upLinkMac"`
		Down string `json:"downLinkMac"`
	} `json:"topologyEdges"`
}

type omadaNetworks struct {
	Data []struct {
		ID   string `json:"id"`
		Name string `json:"name"`
		VLAN int    `json:"vlan"`
	} `json:"data"`
}

type omadaProfiles struct {
	Data []struct {
		Name   string   `json:"name"`
		Native string   `json:"nativeNetworkId"`
		Tagged []string `json:"tagNetworkIds"`
	} `json:"data"`
}

func omadaTopologyCap(o Options) capability.Capability {
	return omadaCap(o, "omada.topology", "Omada controller: how the site is cabled: each switch, access point and gateway with the switch and port it hangs on and the link speed, the VLANs, the port profiles (native and tagged VLANs) and which profile each switch port has.",
		"", omadaOne, func(ctx context.Context, c *omadaClient, site omadaSite, _ omadaInput) (any, error) {
			return c.topology(ctx, site)
		})
}

func (c *omadaClient) topology(ctx context.Context, site omadaSite) (any, error) {
	base := "/sites/" + url.PathEscape(site.ID)
	raw, err := c.getVersion(ctx, "v2", base+"/topology", nil)
	if err != nil {
		return nil, err
	}
	var topo omadaTopologyResult
	if json.Unmarshal(raw, &topo) != nil || topo.Nodes == nil {
		return nil, fmt.Errorf("the Omada controller's topology answer is not understood")
	}
	notes := []any{}
	note := func(what string, err error) { notes = append(notes, cut(what+": "+err.Error(), 240)) }

	devices, switches := topo.devices()
	if len(topo.Nodes) > omadaTopologyDevices {
		note("devices", fmt.Errorf("only the first %d of %d are listed", omadaTopologyDevices, len(topo.Nodes)))
	}
	networks, profiles := c.vlans(ctx, base, note)
	return map[string]any{
		"site": site.Name, "devices": devices, "networks": networks, "profiles": profiles,
		"ports": c.switchPorts(ctx, base, switches, note), "notes": notes,
	}, nil
}

// devices are the controller's devices with their uplink, and the MACs of the switches among them.
func (t omadaTopologyResult) devices() (devices []any, switches []string) {
	up := map[string]string{}
	for _, e := range t.Edges {
		up[e.Down] = e.Up
	}
	devices = []any{}
	for _, n := range t.Nodes {
		if len(devices) >= omadaTopologyDevices {
			break
		}
		if !macRe.MatchString(n.MAC) {
			continue
		}
		d := map[string]any{"mac": n.MAC, "name": cut(n.Name, 120), "type": cut(n.Type, 40), "clients": n.ClientCount}
		if n.Model != "" {
			d["model"] = cut(n.Model, 80)
		}
		if to := up[n.MAC]; macRe.MatchString(to) {
			link := map[string]any{"mac": to}
			if p := n.WiredUpLink.UpLinkPort.Port; p > 0 {
				link["port"] = p
			}
			if speed, ok := omadaSpeeds[n.WiredUpLink.LinkSpeed]; ok {
				link["speed_mbit"] = speed
			}
			d["uplink"] = link
		}
		devices = append(devices, d)
		if strings.EqualFold(n.Type, "switch") {
			switches = append(switches, n.MAC)
		}
	}
	return devices, switches
}

// vlans reads the networks and the port profiles, whose network ids become VLAN numbers.
func (c *omadaClient) vlans(ctx context.Context, base string, note func(string, error)) (networks, profiles []any) {
	networks, profiles = []any{}, []any{}
	page := url.Values{"page": {"1"}, "pageSize": {"100"}}
	var nets omadaNetworks
	if err := c.into(ctx, base+"/lan-networks", page, &nets); err != nil {
		note("networks", err)
		return networks, profiles // without them a profile's network ids say nothing
	}
	vlan := map[string]int{}
	for _, n := range nets.Data {
		if n.VLAN > 0 {
			vlan[n.ID] = n.VLAN
			networks = append(networks, map[string]any{"name": cut(n.Name, 80), "vlan": n.VLAN})
		}
	}
	var profs omadaProfiles
	if err := c.into(ctx, base+"/lan-profiles", page, &profs); err != nil {
		note("port profiles", err)
		return networks, profiles
	}
	for _, p := range profs.Data {
		tagged := []any{}
		for _, id := range p.Tagged {
			if v, ok := vlan[id]; ok {
				tagged = append(tagged, v)
			}
		}
		row := map[string]any{"name": cut(p.Name, 80), "tagged_vlans": tagged}
		if v, ok := vlan[p.Native]; ok {
			row["native_vlan"] = v
		}
		profiles = append(profiles, row)
	}
	return networks, profiles
}

// switchPorts lists each switch's ports with their profile. A switch that is off answers with an
// error: a note, the others are still read.
func (c *omadaClient) switchPorts(ctx context.Context, base string, switches []string, note func(string, error)) []any {
	ports := []any{}
	for i, mac := range switches {
		if i >= omadaTopologySwitches {
			note("ports", fmt.Errorf("only the first %d of %d switches were read", i, len(switches)))
			break
		}
		var sw struct {
			PortList []struct {
				Port    int    `json:"port"`
				Name    string `json:"name"`
				Profile string `json:"profileName"`
			} `json:"portList"`
		}
		if err := c.into(ctx, base+"/switches/"+url.PathEscape(mac), nil, &sw); err != nil {
			note("ports of "+mac, err)
			continue
		}
		for _, p := range sw.PortList {
			if len(ports) >= omadaTopologyPorts {
				note("ports", fmt.Errorf("only the first %d are listed", omadaTopologyPorts))
				return ports
			}
			ports = append(ports, map[string]any{"switch": mac, "port": p.Port, "name": cut(p.Name, 80), "profile": cut(p.Profile, 80)})
		}
	}
	return ports
}

// into reads one path into v.
func (c *omadaClient) into(ctx context.Context, path string, q url.Values, v any) error {
	raw, err := c.get(ctx, path, q)
	if err != nil {
		return err
	}
	if json.Unmarshal(raw, v) != nil {
		return fmt.Errorf("the Omada controller's answer is not understood")
	}
	return nil
}
