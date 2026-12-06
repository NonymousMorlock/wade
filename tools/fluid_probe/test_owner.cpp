// Standalone sanitizer check for command handoff, exceptions and stack lifetime.
// g++ -std=c++17 -pthread -fsanitize=thread tools/fluid_probe/test_owner.cpp -o /tmp/wade-owner-test
#include "../../packages/wade_fluid/native/owner.h"
#include <cassert>
#include <iostream>
#include <stdexcept>

int main() {
    unsigned completed = 0, rejected = 0;
    for (unsigned cycle = 0; cycle < 8; ++cycle) {
        std::thread::id identity;
        OwnerThread owner;
        for (unsigned i = 0; i < 1000; ++i) {
            // Each closure borrows stack data which expires at return.
            const unsigned expected = completed + 1;
            try {
                owner.invoke([&] {
                    const auto tid = std::this_thread::get_id();
                    if (identity == std::thread::id{}) identity = tid;
                    assert(tid == identity);
                    ++completed;
                    assert(completed == expected);
                    if (i % 20 == 0) throw std::runtime_error("Expected probe exception");
                });
                assert(i % 20 != 0);
            } catch (const std::runtime_error&) {
                assert(i % 20 == 0);
                ++rejected;
            }
            assert(identity != std::this_thread::get_id());
            assert(completed == expected);
        }
        // Destruction must join, including immediately after completed work.
    }
    assert(completed == 8000 && rejected == 400);
    std::cout << "8000 synchronous handoffs; 400 propagated exceptions; 8 joined owners\n";
}
