export type Platform = "win-x64" | "win-arm64" | "mac-arm64" | "mac-x64" | "linux-x64" | "linux-arm64";

export const platforms: { id: Platform; label: string }[] = [
  { id: "win-x64", label: "Windows x64" },
  { id: "win-arm64", label: "Windows ARM64" },
  { id: "mac-arm64", label: "macOS Apple Silicon" },
  { id: "mac-x64", label: "macOS Intel" },
  { id: "linux-x64", label: "Linux x64" },
  { id: "linux-arm64", label: "Linux ARM64" },
];

/** Bundled clients per runtime, matching scripts/bundle.py (v1.0.1). */
const full: string[] = ["SQLite", "PostgreSQL", "MySQL", "MariaDB", "SQL Server", "Oracle"];
export const bundled: Record<Platform, string[]> = {
  "win-x64": full,
  "win-arm64": ["SQLite", "MySQL", "MariaDB", "SQL Server", "Oracle"],
  "mac-arm64": full,
  "mac-x64": full.filter((d) => d !== "Oracle"),
  "linux-x64": full,
  "linux-arm64": full,
};

/** README: "IBM Db2 needs the IBM CLI runtime (live-tested on Linux; Windows connection not verified)." */
export const db2Candidate: Platform[] = ["win-x64", "mac-arm64", "linux-x64"];

export interface Database {
  name: string;
  family: "file" | "server";
  note: string;
  prerequisite?: string;
}

export const databases: Database[] = [
  { name: "SQLite", family: "file", note: "Works without a server or an API key. `:memory:` gives a temporary workspace; `--db ./file.sqlite` opens a file." },
  { name: "PostgreSQL", family: "server", note: "Host, port, account and password. F2 lists the databases your account can see. Not bundled on Windows ARM64 (no psycopg-binary win_arm64 wheel)." },
  { name: "MySQL", family: "server", note: "Bundled together with MariaDB and cryptography (except macOS Intel, where caching_sha2_password/sha256_password need TLS or mysql_native_password)." },
  { name: "MariaDB", family: "server", note: "Bundled together with MySQL and cryptography (except macOS Intel)." },
  {
    name: "SQL Server",
    family: "server",
    note: "Needs an ODBC driver and an ODBC manager.",
    prerequisite: "Microsoft ODBC Driver 18, plus unixODBC on Linux and macOS (brew install unixodbc).",
  },
  {
    name: "Oracle",
    family: "server",
    note: "Thin mode. Enter the service name. Supports SYSDBA/SYSOPER modes and admin accounts (SYS, SYSTEM) with role detection, read-only start, and ADMIN badge. Not bundled on macOS Intel (no current cryptography macosx_x86_64 wheel).",
  },
  {
    name: "Db2",
    family: "server",
    note: "Enter the database alias. Does not work on Windows x64 in 1.0.1 (SQL1042C, open issue). Live-tested on Linux only (1.0.0). Not bundled on Windows ARM64, Linux ARM64, or macOS Intel (upstream libdb2.dylib requires GCC libstdc++).",
    prerequisite: "IBM CLI runtime. From source, install the IBM driver with the db2 extra.",
  },
  {
    name: "Access",
    family: "file",
    note: "File based. Use native ACE date syntax, such as Year(#2025-01-02#).",
    prerequisite: "Windows x64 with the matching Microsoft Access Database Engine ODBC driver.",
  },
];
