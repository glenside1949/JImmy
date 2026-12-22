# Roles, locations and who does what

*Settings > People. Added December 17, 2026.*

Every person on People has one or more **role tags**. Each tag says what the person can see and change, and what
work Jimmy puts on their list. Most tags also say **where** they apply: **All** locations, or one or more of our
locations (Manheim, Wyandotte Road and Salem to start). Example: Joey is Parts · Manheim, Danny is Parts · Wyandotte
Road, Kevin is Parts · Salem. There is no "Staff" role: everyone has at least one real role.

Vendors are not on People. They stay on the Vendors list, see only their own cars and steps, and never see other
vendors' names, prices or costs.

## The roles

| Role | Can | Can't |
|---|---|---|
| Admin | Everything an Owner can, plus make, change, turn off or delete Owners and other Admins. | Nothing is off limits. The last Admin can't be removed. |
| Owner | See and edit everything: Owner home, History log, all Settings, add and change people and their roles (everyone except Owners and Admins), give Prompt Permission (Ask Jimmy). | Make, change or delete an Owner or Admin (only an Admin can). |
| Manager (by location) | Sign in to the dashboard; see and edit the whole recon system: board, cars, steps, vendors, estimate approvals up to their limit, costs, notes, covering. | Open Owner home, the History log or owner Settings; change anyone's roles, phone or email. |
| Billing | Sign in to the dashboard; see every car, its full history, invoices and costs; add and void costs; write notes and answer team asks. | Edit cars or steps, approve estimates, move cars, or change people or settings. |
| Check In / Final Check (by location) | Do check-in inspections and final checks on cars at their locations. Each Fail becomes a recon step. | Edit other cars, approve estimates or sign in to the dashboard (unless they also have Manager or Billing). |
| Parts (by location) | Get Parts steps for cars at their locations; mark parts ordered and arrived. | Edit other cars or steps, approve estimates, or sign in. |
| Driver (by location) | See their car moves and the Manheim run; tap Picked up and Delivered. | Edit cars, steps, costs or people. |
| Internal Detail, Wash, Mechanic, Wheel, Misc (by location) | Get the in-house steps of that kind for cars at their locations; mark them done. | Edit other cars or steps, or sign in. |
| Arbitration | Get cars flagged for arbitration at check-in; submit them and follow up on the Arbitration list. | Edit other cars or steps, or sign in. |
| Carfax & CRs | Get a Carfax and a condition report for every car: cars missing either are on their daily list, new cars first, with one text when new cars come in. Work Office > Carfax & CRs. Sign in for that page only. | See or edit other dashboard pages. |
| Pending & Sold | Follow up every week on each pending or sold car until it's paid and titled (Office > Pending & sold). | Change a car's status, or open other dashboard pages. |
| Buyer | Approve estimates on the cars Kintone lists them as Buyer for, up to their limit. | Approve other buyers' cars, or edit cars. |

People shows this same Can / Can't table, so whoever manages roles can pick without asking.

Only Owner, Admin, Manager and Billing sign in to the dashboard (with a code emailed to them, no password). Everyone
else uses their own to-do page link, the car pages it links to, and texts.

## Giving someone a role

1. Settings > People. Tap **Edit [name]'s phone, email and roles** on the person.
2. Tick each role they have. For a role that works by location, tick **All** or the locations it covers.
3. Save. It takes effect right away, and the change is in the History log.

Owners change everyone except Owners and Admins; only an Admin changes an Owner or Admin. Use the filter chips at
the top of People to see everyone with one role, or everyone at one location ("who does Parts at Salem?").

Owners also set, on People > Roles and permissions:
- **Our locations** and the other spellings Kintone uses for each one (like "Wyandotte Rd").
- **Which step type an in-house role always does**, if any (Parts and Detail to start). Internal Mechanic, Wheel, Wash and
  Misc don't need their own Kintone step types: see "Giving a step to an in-house person" below.
- The one-time **Set from where cars are now** button, which gives every car already in stock a processing location
  from where Kintone says it is now.

## Who gets the work for a car

Parts and in-house steps go to the person with that role at the car's **processing location**. If nobody has it
there, they go to whoever has the role for All locations. Check-in and final inspections show only for cars at the
inspector's locations (a car with no known location shows for every inspector). Covering (Team > Covering) still
hands someone's work to another person while they're out.

## Giving a step to an in-house person

Any recon step (body, mechanical, wheels, anything) can go to one of our own people instead of a vendor. In the
vendor box on the car page or on the check-in inspection, pick **In-house: [name] ([role])**. The list shows our
in-house people at the car's location. The step goes on that person's daily list; Kintone keeps the step type with
no vendor and the person as step manager. Moving the step to a vendor later puts the old step manager back.

## Processing location

- Every check-in inspection has a required **Checked in at (our location)** box. It starts on where the car is now.
- That becomes the car's **processing location** for good, even while the car is at a vendor. It's the location
  that processes the car and gets credit for it.
- Managers can change it on the car page (Processing location card). The change is logged with before and after.
- Cars already in stock get theirs from the one-time fill on People, or at their check-in, or on the car page.
- Vendors never see it.

## Location stats and filters

- **Reports > Locations** puts our locations side by side: cars in stock now, off track, at risk, average days in
  stock, cars sold, average days purchase to sale, average days purchase to check-in, average recon dollars per
  car, and the share sold on their first run date. The best number in each column is marked. Pick 30, 60, 90 or
  180 days.
- The **recon board** has a chip for each location to see only that location's cars.
- People can be filtered by role and by location.
