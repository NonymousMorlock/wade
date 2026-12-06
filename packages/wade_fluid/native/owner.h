#pragma once
#include <condition_variable>
#include <exception>
#include <mutex>
#include <thread>

// One synchronous command slot. The serialized C ABI caller retains all input
// and output storage until completion; there is no queued snapshot or work list.
class OwnerThread {
    std::mutex mutex;
    std::condition_variable changed;
    void (*command)(void*) = nullptr;
    void* context = nullptr;
    bool stopping = false;
    std::thread thread;
public:
    OwnerThread() : thread([this] {
        std::unique_lock<std::mutex> lock(mutex);
        for (;;) {
            changed.wait(lock, [this] { return command || stopping; });
            if (stopping) return;
            // Keep the slot occupied while executing. invoke() blocks until
            // it is cleared, including on an exception from the command.
            lock.unlock();
            command(context);
            lock.lock();
            command = nullptr;
            changed.notify_all();
        }
    }) {}
    OwnerThread(const OwnerThread&) = delete;
    OwnerThread& operator=(const OwnerThread&) = delete;
    ~OwnerThread() {
        {
            std::lock_guard<std::mutex> lock(mutex);
            stopping = true;
        }
        changed.notify_all();
        thread.join();
    }
    template<class F> void invoke(F&& function) {
        std::exception_ptr error;
        std::unique_lock<std::mutex> lock(mutex);
        auto work = [&] {
            try { function(); }
            catch (...) { error = std::current_exception(); }
        };
        context = &work;
        command = [](void* context) { (*static_cast<decltype(work)*>(context))(); };
        changed.notify_all();
        changed.wait(lock, [this] { return !command; });
        if (error) std::rethrow_exception(error);
    }
};
