// The site's own address is not known when it is built (one image serves any domain): links that must be absolute
// (canonical, link previews, structured data) use this stand-in, which the server replaces with the real address
// when it sends a page (SITE_PLACEHOLDER in src/resurge/web/hosted.py).
export const SITE = "https://site.invalid";

export const DESCRIPTION = "Free AI competitor analysis. Type a company or its website and get a report on its "
  + "competitors' pricing, features, customers and risks, with an action plan. Every fact links to its source.";
