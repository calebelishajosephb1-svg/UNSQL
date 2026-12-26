// Create a new SQLite exercise file and refuse to overwrite existing data.
const fs = require('node:fs');
const {DatabaseSync} = require('node:sqlite');
const name = 'shipments.sqlite';
fs.closeSync(fs.openSync(name, 'wx', 0o600));
const db = new DatabaseSync(name);
try {
  db.exec('BEGIN');
  db.exec(`
    CREATE TABLE depots(id INTEGER PRIMARY KEY, name TEXT NOT NULL);
    CREATE TABLE shipments(
        id INTEGER PRIMARY KEY, depot_id INTEGER NOT NULL REFERENCES depots(id),
        status TEXT NOT NULL, fee_cents INTEGER NOT NULL, shipped_on TEXT, note TEXT
    );
    CREATE TABLE delivery_notes(id INTEGER PRIMARY KEY, note TEXT NOT NULL);
    CREATE VIEW ready_shipments AS
        SELECT id, fee_cents FROM shipments WHERE status = 'ready';
    INSERT INTO depots VALUES (1,'Harbor'), (2,'Summit'), (3,'Valley');
    INSERT INTO shipments VALUES
        (101,1,'ready',420,'2026-11-01',NULL), (102,1,'sent',680,'2026-11-04','Priority'),
        (103,1,'ready',300,NULL,NULL), (104,2,'sent',750,'2026-11-09',NULL),
        (105,2,'ready',600,'2026-10-31','Fragile'), (106,2,'held',200,NULL,NULL);
    INSERT INTO delivery_notes VALUES (1, 'Synthetic fixture');
  `);
  const row = db.prepare("SELECT COUNT(*) AS total FROM shipments").get();
  if (row.total !== 6) throw Error('Check sample data');
  db.exec('COMMIT');
  console.log('Created shipments.sqlite with six synthetic shipments.');
} finally {
  db.close();
}
