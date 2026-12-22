package tools

import (
	"net/http/httptest"
	"strings"
	"testing"
)

// The shapes are the ones a 5.15 controller answers (read 2026-12-22), with placeholder values.
func omadaTopologyFake() map[string]string {
	return map[string]string{
		"v2:/sites/s1/topology": `{"siteId":"s1","topologyNodes":[
			{"type":"switch","name":"Core","mac":"AA-BB-CC-DD-EE-01","model":"SW28","clientCount":4},
			{"type":"ap","name":"AP Living","mac":"AA-BB-CC-DD-EE-02","model":"AP6","clientCount":2,
			 "wiredUpLink":{"upLinkPort":{"port":8},"linkSpeed":3,"duplex":2},"adminToken":"csecret-67890"},
			{"type":"ap","name":"AP Shed","mac":"AA-BB-CC-DD-EE-03","clientCount":0}],
			"topologyEdges":[
			{"upLinkMac":"AA-BB-CC-DD-EE-01","downLinkMac":"AA-BB-CC-DD-EE-02"},
			{"upLinkMac":"AA-BB-CC-DD-EE-09","downLinkMac":"AA-BB-CC-DD-EE-03"}]}`,
		"/sites/s1/lan-networks": `{"totalRows":2,"data":[
			{"id":"n1","name":"Default","vlan":1,"purpose":1,"gatewaySubnet":"10.0.0.1/24"},
			{"id":"n2","name":"IoT","vlan":40,"purpose":0}]}`,
		"/sites/s1/lan-profiles": `{"totalRows":2,"data":[
			{"id":"p1","name":"All","nativeNetworkId":"n1","tagNetworkIds":["n2","gone"]},
			{"id":"p2","name":"Disable","tagNetworkIds":[]}]}`,
		"/sites/s1/switches/AA-BB-CC-DD-EE-01": `{"portList":[{"port":8,"name":"Living","profileName":"All"}]}`,
	}
}

func TestOmadaTopologySaysWhatHangsWhere(t *testing.T) {
	f := &fakeOmada{t: t, sites: oneSite, override: omadaTopologyFake()}
	srv := httptest.NewServer(f.handler())
	defer srv.Close()
	out, err := invoke(t, omadaOptions(srv.URL, ""), "omada.topology", `{}`)
	if err != nil {
		t.Fatal(err)
	}
	devices := out["devices"].([]any)
	if len(devices) != 3 {
		t.Fatalf("%v", devices)
	}
	up := devices[1].(map[string]any)["uplink"].(map[string]any)
	if up["mac"] != "AA-BB-CC-DD-EE-01" || up["port"] != float64(8) || up["speed_mbit"] != float64(1000) {
		t.Errorf("uplink %v", up)
	}
	if _, has := devices[0].(map[string]any)["uplink"]; has {
		t.Error("the core switch has no uplink")
	}
	// the other end is switched off, so the controller does not list it: the link is still told
	if up := devices[2].(map[string]any)["uplink"].(map[string]any); up["mac"] != "AA-BB-CC-DD-EE-09" {
		t.Errorf("uplink to an unlisted device: %v", up)
	}
	all := out["profiles"].([]any)[0].(map[string]any)
	if tagged := all["tagged_vlans"].([]any); all["native_vlan"] != float64(1) || len(tagged) != 1 || tagged[0] != float64(40) {
		t.Errorf("profile %v", all)
	}
	if off := out["profiles"].([]any)[1].(map[string]any); off["native_vlan"] != nil {
		t.Errorf("a profile without a network: %v", off)
	}
	if p := out["ports"].([]any)[0].(map[string]any); p["profile"] != "All" || p["port"] != float64(8) {
		t.Errorf("port %v", p)
	}
	if notes := out["notes"].([]any); len(notes) != 0 {
		t.Errorf("notes %v", notes)
	}
	if s := mustJSON(out); strings.Contains(s, "csecret") || strings.Contains(s, "10.0.0.1/24") {
		t.Errorf("a field that must not be listed: %s", s)
	}
}

func TestOmadaTopologyStandsWithoutTheOtherPaths(t *testing.T) {
	f := &fakeOmada{t: t, sites: oneSite, override: map[string]string{
		"v2:/sites/s1/topology": omadaTopologyFake()["v2:/sites/s1/topology"],
	}}
	srv := httptest.NewServer(f.handler())
	defer srv.Close()
	out, err := invoke(t, omadaOptions(srv.URL, ""), "omada.topology", `{}`)
	if err != nil {
		t.Fatal(err)
	}
	// the networks and the switch's ports could not be read; the cabling is there and it says so
	if len(out["devices"].([]any)) != 3 || len(out["notes"].([]any)) != 2 {
		t.Errorf("%v", out)
	}
}

func TestOmadaTopologyFailsWhenTheTopologyDoes(t *testing.T) {
	f := &fakeOmada{t: t, sites: oneSite}
	srv := httptest.NewServer(f.handler())
	defer srv.Close()
	if out, err := invoke(t, omadaOptions(srv.URL, ""), "omada.topology", `{}`); err == nil {
		t.Errorf("no topology must be an error, not an empty network: %v", out)
	}
}
