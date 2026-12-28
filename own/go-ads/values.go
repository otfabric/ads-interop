// SPDX-License-Identifier: MIT

package main

import (
	"encoding/hex"
	"fmt"
	"time"

	"github.com/otfabric/go-ads/adscodec"
)

// The contract has one form for each value in JSON. The library decodes a value to Go
// types, and these functions write those in that form: a time as the number that the
// device keeps, in the unit that the contract names, and a VARIANT as its value alone.

// longTimes count nanoseconds; the others milliseconds (TIME, TIME_OF_DAY) or seconds (DATE, DATE_AND_TIME).
var longTimes = map[string]bool{"LTIME": true, "LTIME_OF_DAY": true, "LTOD": true, "LDATE": true, "LDATE_AND_TIME": true, "LDT": true}

// described returns the entry of a type that says what a value of it is made of: that
// of the type itself, or of what an alias stands for.
func described(types *adscodec.Types, name string) (adscodec.DataType, string) {
	for range 16 {
		d, ok := types.Lookup(name)
		if !ok {
			break
		}
		if len(d.Members) > 0 || len(d.Dimensions) > 0 || d.Type == "" || d.Type == name {
			return d, name
		}
		name = d.Type
	}
	return adscodec.DataType{}, name
}

// toJSON converts what the library decoded for a type.
func toJSON(types *adscodec.Types, typ string, v any) (any, error) {
	d, leaf := described(types, typ)
	switch v := v.(type) {
	case adscodec.Variant:
		if v.Type == "" {
			return nil, nil
		}
		if list, ok := v.Value.([]any); ok && v.Array {
			out := make([]any, len(list))
			for i := range list {
				var err error
				if out[i], err = toJSON(types, v.Type, list[i]); err != nil {
					return nil, err
				}
			}
			return out, nil
		}
		return toJSON(types, v.Type, v.Value)
	case time.Duration:
		if longTimes[leaf] {
			return int64(v), nil
		}
		return v.Milliseconds(), nil
	case time.Time:
		if longTimes[leaf] {
			return v.UnixNano(), nil
		}
		return v.Unix(), nil
	case map[string]any:
		out := make(map[string]any, len(v))
		for name, member := range v {
			of := ""
			for _, m := range d.Members {
				if m.Name == name {
					of = m.Type
				}
			}
			var err error
			if out[name], err = toJSON(types, of, member); err != nil {
				return nil, err
			}
		}
		return out, nil
	case []any:
		element, dimensions := d.Type, len(d.Dimensions)
		if dimensions == 0 { // an array that the table has no entry for
			if m := arrayName.FindStringSubmatch(typ); m != nil {
				element, dimensions = m[2], 1+countByte(m[1], ',')
			}
		}
		return listJSON(types, element, v, dimensions)
	case []byte:
		return hex.EncodeToString(v), nil
	case bool, string, int64, uint64, float64, nil:
		return v, nil
	}
	return nil, fmt.Errorf("a value of %T for %s", v, typ)
}

func countByte(s string, c byte) int {
	n := 0
	for i := range len(s) {
		if s[i] == c {
			n++
		}
	}
	return n
}

// listJSON converts an array, which is one list in another for each dimension.
func listJSON(types *adscodec.Types, element string, v []any, dimensions int) (any, error) {
	out := make([]any, len(v))
	for i := range v {
		var err error
		if inner, ok := v[i].([]any); ok && dimensions > 1 {
			out[i], err = listJSON(types, element, inner, dimensions-1)
		} else {
			out[i], err = toJSON(types, element, v[i])
		}
		if err != nil {
			return nil, err
		}
	}
	return out, nil
}

// variantOf reads what write-value takes for a VARIANT: {"type":...,"value":...}, or null.
func variantOf(v any) (adscodec.Variant, error) {
	if v == nil {
		return adscodec.Variant{}, nil
	}
	m, ok := v.(map[string]any)
	typ, isText := m["type"].(string)
	if !ok || !isText || len(m) != 2 {
		return adscodec.Variant{}, usagef(`--value: a VARIANT is {"type":...,"value":...} or null`)
	}
	value, ok := m["value"]
	if !ok {
		return adscodec.Variant{}, usagef(`--value: a VARIANT is {"type":...,"value":...} or null`)
	}
	out := adscodec.Variant{Type: typ, Value: value}
	if a := arrayName.FindStringSubmatch(typ); a != nil {
		out.Type, out.Array = a[2], true
	}
	return out, nil
}
