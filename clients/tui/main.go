package main

import (
	"context"
	"flag"
	"fmt"
	"os"

	tea "charm.land/bubbletea/v2"
	"unsql/tui/app"
	"unsql/tui/session"
)

var (
	version = "0.1.0"
	commit  = "none"
	date    = "unknown"
)

func main() {
	versionFlag := flag.Bool("version", false, "Print client version and exit")
	dbFlag := flag.String("db", "", "Path to SQLite database or database DSN")
	flag.Parse()

	if *versionFlag {
		fmt.Printf("unsql-tui version %s (commit: %s, date: %s)\n", version, commit, date)
		return
	}

	if *dbFlag != "" {
		_ = os.Setenv("UNSQL_DB", *dbFlag)
	}

	sess := session.NewProcessSession()
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()

	if err := sess.Start(ctx); err != nil {
		fmt.Fprintf(os.Stderr, "Error starting UNSQL core session: %v\n", err)
		os.Exit(1)
	}
	defer func() {
		_ = sess.Close()
	}()

	m := app.New(sess)
	p := tea.NewProgram(m)

	if _, err := p.Run(); err != nil {
		fmt.Fprintf(os.Stderr, "TUI error: %v\n", err)
		os.Exit(1)
	}
}
