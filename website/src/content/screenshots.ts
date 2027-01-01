export interface Shot {
  file: string;
  /** natural size */
  w: number;
  h: number;
  title: string;
  alt: string;
  /** visible region of the original, in source pixels */
  crop?: { x: number; y: number; w: number; h: number };
}

const base = (import.meta.env.BASE_URL as string) || "/";
export const shotUrl = (file: string) => `${base}screenshots/${file}`;

const S = { w: 1362, h: 801 };

export const shots: Shot[] = [
  {
    file: "01-home.png",
    ...S,
    title: "Home screen",
    alt: "UNSQL home screen on Oracle 23.26.3.0.0 with an empty composer reading Describe what you want to do, Build mode and the model nvidia/nemotron-3.5-lightning-30b-a3b. The footer shows read-write (policy).",
  },
  {
    file: "02-restaurant-sales.png",
    ...S,
    title: "Completed orders and sales per restaurant",
    alt: "Request: for each restaurant, show completed orders and total sales, highest first. Outcome: success, a six-line SELECT and three rows. Bay Table 12 orders and 1045.68, Spice Harbor 10 and 903.76, Olive Yard 10 and 603.72.",
  },
  {
    file: "03-top-dishes.png",
    ...S,
    title: "Top five dishes by revenue",
    alt: "Request: which five dishes brought in the most revenue from completed orders. Outcome: success, SQL with four additional lines hidden, and five rows from Mushroom Risotto at 162 down to Chocolate Mousse at 126.",
  },
  {
    file: "05-daily-sales.png",
    ...S,
    title: "Daily sales, December 2026",
    alt: "Request: for each calendar day in December 2026, show each restaurant's completed order count, total sales and average order value. Outcome: success with 32 rows and six columns. The first seven rows are Bay Table, one order each, from 104.44 on the first to 104.44 on the seventh.",
  },
  {
    file: "14-customer-status.png",
    ...S,
    title: "Orders per customer and status",
    alt: "Request: for each customer, show the number of orders in each order status. Outcome: success with 16 rows and five columns. Avery Morgan has one cancelled, one completed and one preparing order. Four other customers have three completed orders each.",
  },
  {
    file: "15-create-specials.png",
    ...S,
    title: "Create daily_specials",
    alt: "Request: create a table named daily_specials with item_id as the primary key. Outcome: success in one step, with one CREATE TABLE IF NOT EXISTS statement.",
  },
  {
    file: "16-add-special.png",
    ...S,
    title: "Insert a special, then check it",
    alt: "Request: add Grilled Salmon, menu item 4, to daily specials at 16 dollars. Outcome: INSERT, 1 row changed, in two steps. A check query returns a row_count of 1.",
  },
  {
    file: "17-update-special.png",
    ...S,
    title: "Update the price",
    alt: "Request: change the daily special price for Grilled Salmon, menu item 4, to 15 dollars. Outcome: UPDATE, 1 row changed.",
  },
  {
    file: "18-delete-special.png",
    ...S,
    title: "Delete the row",
    alt: "Request: delete the daily special for Grilled Salmon, menu item 4. Outcome: DELETE, 1 row changed.",
  },
  {
    file: "approval.png",
    ...S,
    title: "Approval card for a PL/SQL block",
    alt: "Approval card titled APPROVAL REQUIRED - HUMAN OPERATOR GATE for an anonymous PL/SQL block that deactivates daily specials. Risk PROGRAMMABLE_EXECUTION. Target DAILY_SPECIALS. Undo is unavailable. A confirmation token DAILY_SPECIALS is required. Deny is selected.",
  },
];

export const shotByFile = (f: string) => shots.find((s) => s.file === f)!;
