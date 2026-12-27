// SPDX-License-Identifier: MIT
//
// Stands in for the unit test library that AdsLib's own tests need, so that
// target.cpp can use a class of those tests. Nothing here tests anything, and
// nothing of the real library, which has another licence, is in the image.
#pragma once

#include <ostream>
#include <string>

namespace fructose
{
template <typename T> struct test_base {
	template <typename... Args> void add_test(Args &&...)
	{
	}
	int run()
	{
		return 0;
	}
};
}

#define fructose_assert(...) ((void)(__VA_ARGS__))
#define fructose_assert_eq(a, b) ((void)(a), (void)(b))
#define fructose_assert_exception(code, type) \
	try {                                 \
		code;                         \
	} catch (const type &) {              \
	}
#define fructose_fail(text) ((void)(text))
