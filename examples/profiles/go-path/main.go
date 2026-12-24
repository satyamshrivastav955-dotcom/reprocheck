package main

import (
	"fmt"
	"runtime"
)

func main() {
	// runtime.Caller embeds the absolute source path in the binary.
	_, file, _, _ := runtime.Caller(0)
	fmt.Println("compiled from", file)
}
