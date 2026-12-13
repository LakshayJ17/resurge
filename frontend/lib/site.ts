// The site's own address is not known when it is built (one image serves any domain): links that must be absolute
// (canonical, link previews, structured data) use this stand-in, which the server replaces with the real address
// when it sends a page (SITE_PLACEHOLDER in src/resurge/web/hosted.py).
export const SITE = "https://site.invalid";

export const DESCRIPTION = "Research companies, products and markets for free. Explore pricing, customer reviews, "
  + "competitors and risks in a report with source links, a PDF and slides.";
