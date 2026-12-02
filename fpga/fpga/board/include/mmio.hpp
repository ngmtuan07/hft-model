// Memory-mapped register access to the KV260 fabric from Linux user space (/dev/mem, needs root).
//
// /dev/mem opened with O_SYNC maps the region as Device memory on the A53: uncached, and accesses to
// one peripheral stay in program order, which is all the FIFO protocol needs.
#pragma once
#include <fcntl.h>
#include <sys/mman.h>
#include <unistd.h>

#include <cerrno>
#include <cstdint>
#include <cstring>
#include <stdexcept>
#include <string>

namespace board {

class Mmio {
public:
    Mmio(uint64_t phys, size_t len, const std::string& dev = "/dev/mem") {
        const long page = sysconf(_SC_PAGESIZE);
        const uint64_t base = phys & ~uint64_t(page - 1);
        off_ = size_t(phys - base);
        len_ = (len + off_ + size_t(page) - 1) & ~size_t(page - 1);
        fd_ = ::open(dev.c_str(), O_RDWR | O_SYNC);
        if (fd_ < 0) throw std::runtime_error("open " + dev + ": " + std::strerror(errno) + " (run as root on the board)");
        void* p = ::mmap(nullptr, len_, PROT_READ | PROT_WRITE, MAP_SHARED, fd_, off_t(base));
        if (p == MAP_FAILED) {
            ::close(fd_);
            throw std::runtime_error("mmap " + dev + " at 0x" + hex(phys) + ": " + std::strerror(errno));
        }
        map_ = static_cast<volatile uint8_t*>(p);
    }
    ~Mmio() {
        if (map_) ::munmap(const_cast<uint8_t*>(map_), len_);
        if (fd_ >= 0) ::close(fd_);
    }
    Mmio(const Mmio&) = delete;
    Mmio& operator=(const Mmio&) = delete;

    // Raw pointer into the mapping, for wide (128-bit) accesses that rd()/wr() cannot express.
    volatile uint8_t* ptr(uint32_t reg) const { return map_ + off_ + reg; }

    uint32_t rd(uint32_t reg) const { return *reinterpret_cast<volatile const uint32_t*>(map_ + off_ + reg); }
    void wr(uint32_t reg, uint32_t v) { *reinterpret_cast<volatile uint32_t*>(map_ + off_ + reg) = v; }

    // Wait until every earlier register access has completed. Accesses to different peripherals (the FIFO and
    // the cycle counter) are not ordered with each other on the A53 without it.
    static void fence() {
#if defined(__aarch64__)
        asm volatile("dsb sy" ::: "memory");
#else
        __sync_synchronize();
#endif
    }

    static std::string hex(uint64_t v) { char b[24]; std::snprintf(b, sizeof(b), "%llx", (unsigned long long)v); return b; }

private:
    int fd_ = -1;
    volatile uint8_t* map_ = nullptr;
    size_t off_ = 0, len_ = 0;
};

}  // namespace board
