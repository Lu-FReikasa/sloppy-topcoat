package deskhelper

import (
	"net/url"
	"strings"
	"unicode/utf8"
)

// The browser extension's reads (#322, D131): the agent reads the pages of the tabs the person
// allowed with a click in the Topcoat extension (Chrome and Edge). The browser starts the helper's
// program as its native messaging host, which relays to the helper of the session; the node asks
// the helper like for any other read. The extension and the helper already leave out private
// windows, field values, Topcoat's own pages and anything but http and https pages; the node checks
// the facts it gets again (FilterTabs, FilterPage), and also leaves out the hub's own address.
const (
	// OpBrowserTabs lists the tabs the person allowed.
	OpBrowserTabs = "browser_tabs"
	// OpBrowserPage reads the page of one of them.
	OpBrowserPage = "browser_page"
	// MaxTabs, MaxPageText and MaxLinks cap a reply as the helper does.
	MaxTabs     = 50
	MaxPageText = 60000
	MaxLinks    = 60
)

// Tab is a tab the person allowed: its browser's program, the browser's id for it, its address and
// title.
type Tab struct {
	Browser string `json:"browser"`
	Tab     uint64 `json:"tab"`
	URL     string `json:"url"`
	Title   string `json:"title"`
}

// PageLink is a link of a page.
type PageLink struct {
	Text string `json:"text"`
	Href string `json:"href"`
}

// Page is what the extension read of one allowed tab: its visible text in reading order (headings
// marked with #), its links, and how many form fields it left out (it reads no field values, so no
// password either).
type Page struct {
	Browser       string     `json:"browser"`
	Tab           uint64     `json:"tab"`
	URL           string     `json:"url"`
	Title         string     `json:"title"`
	Text          string     `json:"text"`
	Links         []PageLink `json:"links,omitempty"`
	FieldsSkipped int        `json:"fields_skipped,omitempty"`
	Truncated     bool       `json:"truncated,omitempty"`
}

// webPage says whether an address may be read: http or https, and not on the hub's own origin
// (Topcoat's web GUI in an ordinary tab is never read; the extension also looks for its marker).
func webPage(raw, hubOrigin string) bool {
	u, err := url.Parse(strings.TrimSpace(raw))
	if err != nil || (u.Scheme != "http" && u.Scheme != "https") || u.Host == "" {
		return false
	}
	if hubOrigin != "" {
		if h, err := url.Parse(hubOrigin); err == nil && strings.EqualFold(u.Hostname(), h.Hostname()) {
			return false
		}
	}
	return true
}

// cutTo keeps at most max characters and never splits one.
func cutTo(s string, max int) (string, bool) {
	if utf8.RuneCountInString(s) <= max {
		return s, false
	}
	return string([]rune(s)[:max]), true
}

// FilterTabs drops the tabs the rules withhold (a browser on the deny lists, an address that is not
// a web page or is the hub's, a title marked private) and caps the list; it says how many it
// dropped.
func (r Rules) FilterTabs(in []Tab, hubOrigin string) ([]Tab, int) {
	out, withheld := []Tab{}, 0
	for _, t := range in {
		if t.Browser == "" || r.deniedProcess(t.Browser) || !webPage(t.URL, hubOrigin) || r.privateTitle(t.Title) {
			withheld++
			continue
		}
		if len(out) == MaxTabs {
			break
		}
		t.Title = cut(t.Title)
		out = append(out, t)
	}
	return out, withheld
}

// FilterPage withholds a page the rules would not list as a tab (false), and cuts its text, title
// and links.
func (r Rules) FilterPage(p Page, hubOrigin string) (Page, bool) {
	if _, n := r.FilterTabs([]Tab{{Browser: p.Browser, Tab: p.Tab, URL: p.URL, Title: p.Title}}, hubOrigin); n > 0 {
		return Page{}, false
	}
	p.Title = cut(p.Title)
	var cutText bool
	p.Text, cutText = cutTo(p.Text, MaxPageText)
	links := []PageLink{}
	for _, l := range p.Links {
		if !webPage(l.Href, hubOrigin) {
			continue
		}
		if len(links) == MaxLinks {
			p.Truncated = true
			break
		}
		l.Text = cut(l.Text)
		links = append(links, l)
	}
	p.Links = links
	p.Truncated = p.Truncated || cutText
	return p, true
}
