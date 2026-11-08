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

func main() {
	dbFlag := flag.String("db", "", "Path to SQLite database or database DSN")
	flag.Parse()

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
