#pragma once

#include <cmath>

namespace polargraph_config
{

// Numeric settings shared with offline sender preflight.
#define PLOTTER_LIMIT(name, value) constexpr double name = value;
#include "PlotterLimits.def"
#undef PLOTTER_LIMIT

const double kOriginCableMm = std::hypot(kAnchorSpacingMm / 2, kOriginDepthMm);

constexpr double kStepsPerMm =
	(kFullStepsPerRevolution * kMicrostepsPerFullStep) /
	(3.14159265358979323846 * kSpoolDiameterMm);
constexpr double kEffectiveMotorCommandScale =
	kMotorCommandScale * kPayoutScale;

constexpr int kLeftPayoutStepSign = -1;
constexpr int kRightPayoutStepSign = 1;

constexpr double kSafetyMaxGondolaAccelerationMmPerSecond2 = 500.0;
constexpr double kSafetyMaxGondolaJerkMmPerSecond3 = 2000.0;
constexpr unsigned long kTrajectoryUpdateIntervalUs = 1000;

constexpr int kPenServoPin = 7;

}
