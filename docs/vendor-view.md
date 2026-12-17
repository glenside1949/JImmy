# View as vendor

Owners and managers see exactly what one vendor sees, screen by screen, without signing in as them and
without changing anything (Marc, Dec 17, before the Mon Dec 21 vendor launch).

**Where:** Settings > Vendors ("See what a vendor sees" card and a button on every vendor row), the Vendor
agreement list and each vendor's agreement page, vendor rows on Text consent, and "Preview" next to View on
vendors' private page links. Settings search finds it ("preview", "view as vendor").

**Screens, in the order a vendor meets them**

1. Welcome email: To, Subject, the email as designed, and the plain-text version.
2. Agreement and text consent: the signing page as an unsigned vendor sees it.
3. Work page: their list, inside a phone frame.
4. First-time tour.
5. One car: the page a text about one car opens (pick the car on the right).
6. Texts: every kind of text Jimmy sends a vendor, using one of their cars, plus the last texts Jimmy really sent them.

**Sample cars** (checkbox): made-up cars, one in each state (send estimate, before photos, waiting on Glenside,
job in progress, completed photos, final invoice), so a vendor with nothing open still shows every card.

**Read-only, by design**
- The vendor page is drawn with `preview=True`: no `page_opened` event, and their first-time tour is not marked seen.
- Every button posts to `/dashboard/vendor-view/<mode>/<id>/...`, which saves nothing and shows
  "Preview only: nothing was saved or sent. On their real page, Jimmy would ...".
- File pickers are emptied before a form leaves the browser; the GPS prompt is removed.
- Links to the vendor's real page are pointed back at the preview.
- Each preview is logged as `vendor_preview` (who looked, which vendor, which screen) and shows in History.

Code: `jimmy/vendorview.py`; tests: `tests/test_vendorview.py`.
