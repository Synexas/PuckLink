// PuckLink.exe: unpacks the bundled app once into %LOCALAPPDATA%\PuckLink, then starts it.
package main

import (
	"archive/zip"
	"bytes"
	"crypto/sha256"
	_ "embed"
	"encoding/hex"
	"fmt"
	"io"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"syscall"
	"unsafe"
)

//go:embed payload.zip
var payload []byte

func fail(err error) {
	text, _ := syscall.UTF16PtrFromString("PuckLink couldn't start.\n\n" + err.Error())
	title, _ := syscall.UTF16PtrFromString("PuckLink")
	syscall.NewLazyDLL("user32.dll").NewProc("MessageBoxW").Call(0,
		uintptr(unsafe.Pointer(text)), uintptr(unsafe.Pointer(title)), 0x10)
	os.Exit(1)
}

func unpack(dir string) error {
	z, err := zip.NewReader(bytes.NewReader(payload), int64(len(payload)))
	if err != nil {
		return err
	}
	for _, f := range z.File {
		if !filepath.IsLocal(f.Name) {
			return fmt.Errorf("bad path %q", f.Name)
		}
		path := filepath.Join(dir, f.Name)
		if f.FileInfo().IsDir() {
			continue
		}
		if err := os.MkdirAll(filepath.Dir(path), 0o755); err != nil {
			return err
		}
		in, err := f.Open()
		if err != nil {
			return err
		}
		out, err := os.Create(path)
		if err == nil {
			_, err = io.Copy(out, in)
			if e := out.Close(); err == nil {
				err = e
			}
		}
		in.Close()
		if err != nil {
			return err
		}
	}
	return nil
}

func main() {
	base, err := os.UserCacheDir() // %LOCALAPPDATA%
	if err != nil {
		fail(err)
	}
	base = filepath.Join(base, "PuckLink")
	sum := sha256.Sum256(payload)
	name := "app-" + hex.EncodeToString(sum[:6])
	dir := filepath.Join(base, name)
	if _, err := os.Stat(dir); err != nil {
		if err := os.MkdirAll(base, 0o755); err != nil {
			fail(err)
		}
		temp, err := os.MkdirTemp(base, "new-")
		if err != nil {
			fail(err)
		}
		if err := unpack(temp); err != nil {
			os.RemoveAll(temp)
			fail(err)
		}
		if err := os.Rename(temp, dir); err != nil {
			os.RemoveAll(temp)
			if _, e := os.Stat(dir); e != nil { // fine if a second double-click got there first
				fail(err)
			}
		}
		// Clear out older versions. One that is still running can't be renamed, so it is left alone.
		old, _ := os.ReadDir(base)
		for _, d := range old {
			if strings.HasPrefix(d.Name(), "app-") && d.Name() != name {
				gone := filepath.Join(base, "old-"+d.Name())
				if os.Rename(filepath.Join(base, d.Name()), gone) == nil {
					os.RemoveAll(gone)
				}
			}
		}
	}
	args := append([]string{filepath.Join(dir, "app", "pucklink.py")}, os.Args[1:]...)
	cmd := exec.Command(filepath.Join(dir, "pythonw.exe"), args...)
	cmd.Dir = dir
	if err := cmd.Start(); err != nil {
		fail(err)
	}
}
