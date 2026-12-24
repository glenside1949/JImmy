# Inventory (Cars > Inventory)

Marc, Dec 22: an inventory page "where we can sort by days in stock, price, or any of the other fields", "in stock and
pending only. And the ability to hide pending", and "add any field in the system to the list view. Save it as a view
name and then sort by it". Starting fields (Marc): buyer, source, year, make, model, location, with days in stock and price. Target Run Date joined them the same day ("It should have run dates").

Code: `jimmy/inventory.py`. Table `inventory_views`. Tests: `tests/test_inventory.py`.

## How it works
- One row per car whose Kintone Status is In stock or Pending. Opens with the car here longest at the top.
- Click a column's name to sort, again to flip. Blanks always go last.
- Click anywhere on a car's row to open its page. Back returns to the same view, sort and Hide pending.
- On a phone each car is a card: stock, year, make and model on top, the other fields under it. Marc asked for computers only on Dec 22, then for phones too on Dec 23.
- **Hide pending** leaves only the cars in stock.
- **Choose fields**: Jimmy's own fields, then every field on the Kintone Inventory record (a new one shows up by itself).
  Fields an owner hid in Settings are left out.
- **Save as a new view** keeps the fields, the sort and Hide pending under a name.

- **Export CSV and Print** (Marc, Dec 23) sit at the right above the list, as on every other list in Jimmy (`jimmy/listout.py`,
  docs/export-print.md). Both follow the view, the sort and Hide pending, and add In stock or Pending as its own column.

## Rules
- Money fields are for Owners, Admins and Billing, like the Purchase and floor plan card. Managers don't get them in the
  list of fields, in someone else's view, or as a sort. A Kintone field counts as money by its name or because Jimmy
  already uses it as one (cost boxes, the auction sheet, floor plan fields).
- Price = the purchase price on the car page: typed in Jimmy, else Kintone.

## My guesses (easy to change)
- Saved views are shared with everyone who signs in. Only the person who made one, or an owner, can change or delete it.
- When in doubt a Kintone field is treated as money.

## Adding one of Jimmy's own fields
One line in `FIELDS`: key, name, group, kind and where it comes from. Read tables once in `Ctx`, never per car.
