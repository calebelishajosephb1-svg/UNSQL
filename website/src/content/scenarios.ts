export type Cell = string | number;

export interface Scenario {
  id: "A" | "B" | "C" | "D";
  /** Short question, typed in the hero composer. */
  question: string;
  /** Full request exactly as the screenshot shows it. */
  request: string;
  sql: string[];
  /** "4 additional lines" shown under the SQL in screenshot 03. */
  additionalLines?: number;
  columns: string[];
  numeric: boolean[];
  rows: Cell[][];
  totalRows: number;
  rowsNote?: string;
  screenshot: string;
  keywords: string[];
}

export const scenarios: Scenario[] = [
  {
    id: "A",
    question: "For each restaurant, show the number of completed orders and total sales, with the highest sales first.",
    request: "For each restaurant, show the number of completed orders and total sales, with the highest sales first.",
    sql: [
      "SELECT r.restaurant_id, r.name, COUNT(o.order_id) AS completed_orders, SUM(o.total_amount) AS total_sales",
      "FROM restaurants r",
      "JOIN restaurant_orders o ON r.restaurant_id = o.restaurant_id",
      "WHERE o.status = 'completed'",
      "GROUP BY r.restaurant_id, r.name",
      "ORDER BY total_sales DESC",
    ],
    columns: ["RESTAURANT_ID", "NAME", "COMPLETED_ORDERS", "TOTAL_SALES"],
    numeric: [true, false, true, true],
    rows: [
      [1, "Bay Table", 12, 1045.68],
      [3, "Spice Harbor", 10, 903.76],
      [2, "Olive Yard", 10, 603.72],
    ],
    totalRows: 3,
    screenshot: "02-restaurant-sales.png",
    keywords: ["restaurant", "completed", "orders", "total", "sales", "highest", "first"],
  },
  {
    id: "B",
    question: "Which five dishes brought in the most revenue from completed orders?",
    request:
      "Which five dishes brought in the most revenue from completed orders? Show the restaurant, dish, quantity and revenue.",
    sql: [
      "SELECT r.name AS restaurant_name, m.name AS dish_name, SUM(oi.quantity) AS quantity, SUM(oi.quantity * oi.unit_price) AS revenue",
      "FROM restaurant_orders o",
      "JOIN restaurants r ON o.restaurant_id = r.restaurant_id",
      "JOIN order_items oi ON o.order_id = oi.order_id",
      "JOIN menu_items m ON oi.item_id = m.item_id",
    ],
    additionalLines: 4,
    columns: ["RESTAURANT_NAME", "DISH_NAME", "QUANTITY", "REVENUE"],
    numeric: [false, false, true, true],
    rows: [
      ["Bay Table", "Mushroom Risotto", 6, 162],
      ["Bay Table", "Fish Tacos", 6, 150],
      ["Spice Harbor", "Butter Chicken", 6, 144],
      ["Bay Table", "Grilled Salmon", 6, 138],
      ["Bay Table", "Chocolate Mousse", 6, 126],
    ],
    totalRows: 5,
    screenshot: "03-top-dishes.png",
    keywords: ["dishes", "dish", "revenue", "five", "top", "most", "menu"],
  },
  {
    id: "C",
    question:
      "For each calendar day in December 2026, show each restaurant's completed order count, total sales and average order value.",
    request:
      "For each calendar day in December 2026, show each restaurant's completed order count, total sales and average order value. Group by restaurant and day.",
    sql: [
      "SELECT r.restaurant_id, r.name, TO_CHAR(o.ordered_at, 'YYYY-MM-DD') AS day, COUNT(DISTINCT o.order_id) AS completed_orders, SUM(o.subtotal + o.tax_amount + o.tip_amount) AS total_sales, AVG(o.subtotal + o.tax_amount + o.tip_amount) AS average_order_value FROM restaurant_orders o JOIN restaurants r ON o.restaurant_id = r.restaurant_id WHERE o.status = 'completed' AND o.ordered_at >= DATE '2026-12-01' AND o.ordered_at < DATE '2027-01-01' GROUP BY r.restaurant_id, r.name, TO_CHAR(o.ordered_at, 'YYYY-MM-DD') ORDER BY r.restaurant_id, day",
    ],
    columns: ["RESTAURANT_ID", "NAME", "DAY", "COMPLETED_ORDERS", "TOTAL_SALES", "AVERAGE_ORDER_VALUE"],
    numeric: [true, false, false, true, true, true],
    rows: [
      [1, "Bay Table", "2026-12-01", 1, 104.44, 104.44],
      [1, "Bay Table", "2026-12-02", 1, 63.72, 63.72],
      [1, "Bay Table", "2026-12-03", 1, 106.6, 106.6],
      [1, "Bay Table", "2026-12-04", 1, 69.12, 69.12],
      [1, "Bay Table", "2026-12-05", 1, 108.76, 108.76],
      [1, "Bay Table", "2026-12-06", 1, 70.2, 70.2],
      [1, "Bay Table", "2026-12-07", 1, 104.44, 104.44],
    ],
    totalRows: 32,
    rowsNote: "first 7 of 32 rows",
    screenshot: "05-daily-sales.png",
    keywords: ["day", "december", "2026", "calendar", "average", "daily"],
  },
  {
    id: "D",
    question: "For each customer, show the number of orders in each order status.",
    request: "For each customer, show the number of orders in each order status.",
    sql: [
      "SELECT c.customer_id, c.first_name, c.last_name, o.status AS order_status, COUNT(o.order_id) AS order_count",
      "FROM customers c",
      "LEFT JOIN restaurant_orders o ON c.customer_id = o.customer_id",
      "GROUP BY c.customer_id, c.first_name, c.last_name, o.status",
      "ORDER BY c.customer_id, o.status",
    ],
    columns: ["CUSTOMER_ID", "FIRST_NAME", "LAST_NAME", "ORDER_STATUS", "ORDER_COUNT"],
    numeric: [true, false, false, false, true],
    rows: [
      [1, "Avery", "Morgan", "cancelled", 1],
      [1, "Avery", "Morgan", "completed", 1],
      [1, "Avery", "Morgan", "preparing", 1],
      [2, "Sam", "Patel", "completed", 3],
      [3, "Jordan", "Lee", "completed", 3],
      [4, "Taylor", "Reed", "completed", 3],
      [5, "Casey", "Rivera", "completed", 3],
    ],
    totalRows: 16,
    rowsNote: "first 7 of 16 rows",
    screenshot: "14-customer-status.png",
    keywords: ["customer", "customers", "status", "order", "orders"],
  },
];

export interface SpecialRow {
  itemId: number;
  price: number;
}

export interface SpecialStep {
  n: 1 | 2 | 3 | 4;
  label: string;
  verb: string;
  request: string;
  sql: string[];
  outcome: string;
  /** Result of the check query shown in screenshot 16 */
  check?: { columns: string[]; rows: Cell[][] };
  screenshot: string;
  caption: string;
  table: { exists: boolean; row: SpecialRow | null; struck: boolean };
}

export const specialColumns = ["item_id", "special_price", "start_date", "end_date", "is_active"];

export const specialSteps: SpecialStep[] = [
  {
    n: 1,
    label: "Create",
    verb: "CREATE",
    request: "Create a table named daily_specials with item_id, special_price, start_date, end_date and is_active. Make item_id the primary key.",
    sql: [
      "CREATE TABLE IF NOT EXISTS daily_specials (item_id NUMBER PRIMARY KEY, special_price NUMBER, start_date DATE, end_date DATE, is_active CHAR NOT NULL)",
    ],
    outcome: "Successfully executed plan, 1 step.",
    screenshot: "15-create-specials.png",
    caption: "The table is created. The terminal shows one step and one line of SQL.",
    table: { exists: true, row: null, struck: false },
  },
  {
    n: 2,
    label: "Insert",
    verb: "INSERT",
    request: "Add Grilled Salmon, menu item 4, to daily specials at 16 dollars and mark it active.",
    sql: ["SELECT COUNT(*) AS row_count FROM DAILY_SPECIALS WHERE ITEM_ID = 4 AND SPECIAL_PRICE = 16 AND IS_ACTIVE = 'Y';"],
    outcome: "INSERT · 1 row changed",
    check: { columns: ["ROW_COUNT"], rows: [[1]] },
    screenshot: "16-add-special.png",
    caption: "One row is inserted. A check query then returns 1. The terminal shows the check query, not the INSERT.",
    table: { exists: true, row: { itemId: 4, price: 16 }, struck: false },
  },
  {
    n: 3,
    label: "Update",
    verb: "UPDATE",
    request: "Change the daily special price for Grilled Salmon, menu item 4, to 15 dollars.",
    sql: ["UPDATE DAILY_SPECIALS SET SPECIAL_PRICE = 15 WHERE ITEM_ID = 4"],
    outcome: "UPDATE · 1 row changed",
    screenshot: "17-update-special.png",
    caption: "The price goes from 16 to 15 for item 4. One row changed.",
    table: { exists: true, row: { itemId: 4, price: 15 }, struck: false },
  },
  {
    n: 4,
    label: "Delete",
    verb: "DELETE",
    request: "Delete the daily special for Grilled Salmon, menu item 4.",
    sql: ["DELETE FROM DAILY_SPECIALS WHERE ITEM_ID = 4;"],
    outcome: "DELETE · 1 row changed",
    screenshot: "18-delete-special.png",
    caption: "The row for item 4 is deleted. One row changed. The table is empty.",
    table: { exists: true, row: null, struck: true },
  },
];

export const gated = {
  request:
    "Use an anonymous PL/SQL block with a cursor and loop over daily specials. For each active special whose end date is before today and whose price is above 17 dollars, mark it inactive. Print the item number and price for each change.",
  sql: [
    "BEGIN",
    "  FOR r IN (SELECT ITEM_ID, SPECIAL_PRICE FROM DAILY_SPECIALS WHERE IS_ACTIVE = 'Y' AND END_DATE < CURRENT_DATE AND SPECIAL_PRICE > 17) LOOP",
    "    UPDATE DAILY_SPECIALS SET IS_ACTIVE = 'N' WHERE ITEM_ID = r.ITEM_ID;",
    "    DBMS_OUTPUT.PUT_LINE('ITEM ' || r.ITEM_ID || ': PRICE ' || r.SPECIAL_PRICE);",
    "  END LOOP;",
    "END;",
  ],
  risk: "PROGRAMMABLE_EXECUTION",
  target: "DAILY_SPECIALS",
  undo: "UNAVAILABLE",
  undoReason: "A committed change has no verified reversal at approval time.",
  verify: "Verify state of DAILY_SPECIALS",
  token: "DAILY_SPECIALS",
  screenshot: "approval.png",
} as const;

export const heroLoopScenarioIds = ["A", "B", "C", "D"] as const;

export const quickStart = {
  sql: [
    "WITH orders(region, amount) AS (",
    "  VALUES ('North', 42), ('South', 19), ('North', 18)",
    ")",
    "SELECT region, SUM(amount) AS revenue",
    "FROM orders GROUP BY region ORDER BY revenue DESC;",
  ],
  expected: "Expected: North 60, South 19.",
};

export const scenarioLabels: Record<Scenario["id"], string> = {
  A: "Sales per restaurant",
  B: "Top five dishes",
  C: "Daily sales, December 2026",
  D: "Orders per customer and status",
};
