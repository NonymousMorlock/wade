#include "SPlisHSPlasH/SPHKernels.h"
#include <cmath>
#include <iostream>
#include <limits>

using namespace SPH;
INIT_LOGGING
Real AdhesionKernel::m_radius;
Real AdhesionKernel::m_k;
Real AdhesionKernel::m_W_zero;

int main() {
    unsigned failures = 0, checks = 0;
    auto check = [&](bool ok) { ++checks; if (!ok) ++failures; };
    for (Real h : {Real(.02), Real(.02666666666666667), Real(.04)}) {
        AdhesionKernel::setRadius(h);
        for (Real q : {Real(0), Real(.5), Real(.5001), Real(.6), Real(.75), Real(.9), Real(1), Real(1.001)}) {
            const Real r = q*h;
            const long double x = r, radius = h;
            const long double term = 2*(radius-x)*(2*x/radius-1);
            const long double expected = (x > radius/2 && x < radius)
                ? .007L/std::pow(radius, 3.25L)*std::pow(term, .25L) : 0;
            const auto actual = AdhesionKernel::W(r);
            check(std::isfinite(actual) && actual >= 0);
            check(std::abs(actual-expected) < 2e-4L*std::max(1.L, expected));
        }
        // Neighbours at the support edge expose cancellation in the expanded
        // fourth-root argument, including vector lengths rounded across h.
        Real r = h;
        for (int i = 0; i < 32; ++i) {
            for (int angle = 0; angle < 1000; ++angle) {
                const double a = angle*.013;
                const Vector3r p(r*std::cos(a), r*std::sin(a), 0);
                const auto scalar = AdhesionKernel::W(r);
                const auto vector = AdhesionKernel::W(p);
                check(std::isfinite(scalar) && scalar >= 0);
                check(std::isfinite(vector) && vector >= 0);
            }
            r = std::nextafter(r, Real(0));
        }
    }
    std::cout << checks << " adhesion checks; " << failures << " failures; Real=" << sizeof(Real) << '\n';
    return failures ? 1 : 0;
}
