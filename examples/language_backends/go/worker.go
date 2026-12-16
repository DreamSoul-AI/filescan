package fixture

import "example.com/filescan-fixture/helper"

type Worker struct{}
type Other struct{}

func (Worker) Run(value int) int { return helper.Bump(value) }
func (Other) Run(value int) int { return value }
