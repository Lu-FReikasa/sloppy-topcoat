package deskhelper

import (
	"strings"
	"testing"
)

const hub = "https://hub.example.lan:8443"

func TestFilterTabsLeavesOutWhatIsNotAWebPageOfAnAllowedBrowser(t *testing.T) {
	r := NewRules([]string{"vivaldi.exe"})
	in := []Tab{
		{Browser: "chrome.exe", Tab: 1, URL: "https://example.org/a", Title: "A"},
		{Browser: "msedge.exe", Tab: 2, URL: "http://wiki.example.lan/page", Title: "Wiki"},
		{Browser: "chrome.exe", Tab: 3, URL: "file:///C:/Users/x/a.txt", Title: "a.txt"},
		{Browser: "chrome.exe", Tab: 4, URL: "chrome://settings", Title: "Settings"},
		{Browser: "chrome.exe", Tab: 5, URL: "https://HUB.example.lan/#/chat", Title: "Topcoat"},
		{Browser: "chrome.exe", Tab: 6, URL: "https://example.org/b", Title: "B - InPrivate"},
		{Browser: "vivaldi.exe", Tab: 7, URL: "https://example.org/c", Title: "C"},
		{Browser: "topcoat.exe", Tab: 8, URL: "https://example.org/d", Title: "D"},
		{Browser: "", Tab: 9, URL: "https://example.org/e", Title: "E"},
	}
	out, withheld := r.FilterTabs(in, hub)
	if len(out) != 2 || out[0].Tab != 1 || out[1].Tab != 2 || withheld != 7 {
		t.Fatalf("got %+v, withheld %d", out, withheld)
	}
	// without a hub address the hub's own page is still left out by the extension; here it passes
	if out, _ := r.FilterTabs(in[4:5], ""); len(out) != 1 {
		t.Fatalf("no hub origin: %+v", out)
	}
}

func TestFilterPageCutsTheTextAndKeepsOnlyWebLinks(t *testing.T) {
	r := NewRules(nil)
	links := []PageLink{{Text: "Mail", Href: "mailto:x@example.org"}, {Text: "Hub", Href: hub + "/"}}
	for i := 0; i < MaxLinks+5; i++ {
		links = append(links, PageLink{Text: "L", Href: "https://example.org/l"})
	}
	p, ok := r.FilterPage(Page{
		Browser: "chrome.exe", Tab: 1, URL: "https://example.org/a", Title: "A",
		Text: strings.Repeat("ä", MaxPageText+3), Links: links,
	}, hub)
	if !ok || len([]rune(p.Text)) != MaxPageText || !p.Truncated || len(p.Links) != MaxLinks {
		t.Fatalf("ok %v, text %d, truncated %v, links %d", ok, len([]rune(p.Text)), p.Truncated, len(p.Links))
	}
	for _, l := range p.Links {
		if l.Href != "https://example.org/l" {
			t.Fatalf("kept %q", l.Href)
		}
	}
	if _, ok := r.FilterPage(Page{Browser: "chrome.exe", Tab: 2, URL: hub + "/#/admin", Title: "Topcoat"}, hub); ok {
		t.Fatal("the hub's own page was passed on")
	}
	if _, ok := r.FilterPage(Page{Browser: "keepassxc.exe", Tab: 2, URL: "https://example.org/", Title: "x"}, hub); ok {
		t.Fatal("a denied program was passed on")
	}
}
