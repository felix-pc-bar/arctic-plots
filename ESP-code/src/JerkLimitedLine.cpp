#include "JerkLimitedLine.h"

#include <algorithm>
#include <cmath>

namespace polargraph
{

JerkLimitedLine::JerkLimitedLine()
	: start{0.0, 0.0},
	  delta{0.0, 0.0},
	  distance(0.0),
	  duration(0.0),
	  valid(false)
{
}

bool JerkLimitedLine::begin(
	const Point& from,
	const Point& to,
	double maxSpeed,
	double maxAcceleration,
	double maxJerk)
{
	valid = false;
	if (!std::isfinite(from.x) || !std::isfinite(from.y) ||
		!std::isfinite(to.x) || !std::isfinite(to.y) ||
		!std::isfinite(maxSpeed) || maxSpeed <= 0.0 ||
		!std::isfinite(maxAcceleration) || maxAcceleration <= 0.0 ||
		!std::isfinite(maxJerk) || maxJerk <= 0.0)
	{
		return false;
	}

	start = from;
	delta = {to.x - from.x, to.y - from.y};
	distance = std::hypot(delta.x, delta.y);
	if (!std::isfinite(distance))
	{
		return false;
	}

	if (distance == 0.0)
	{
		duration = 0.0;
		valid = true;
		return true;
	}

	const double speedDuration = 1.875 * distance / maxSpeed;
	const double accelerationDuration = std::sqrt(5.773502691896258 * distance / maxAcceleration);
	const double jerkDuration = std::cbrt(60.0 * distance / maxJerk);
	duration = std::max(speedDuration, std::max(accelerationDuration, jerkDuration));
	valid = std::isfinite(duration) && duration > 0.0;
	return valid;
}

void JerkLimitedLine::sample(
	double elapsedSeconds,
	Point& position,
	Point& velocity) const
{
	if (!valid || duration == 0.0 || elapsedSeconds <= 0.0)
	{
		position = start;
		velocity = {0.0, 0.0};
		return;
	}
	if (elapsedSeconds >= duration)
	{
		position = {start.x + delta.x, start.y + delta.y};
		velocity = {0.0, 0.0};
		return;
	}

	const double u = elapsedSeconds / duration;
	const double u2 = u * u;
	const double u3 = u2 * u;
	const double u4 = u3 * u;
	const double u5 = u4 * u;
	const double progress = 10.0 * u3 - 15.0 * u4 + 6.0 * u5;
	const double progressRate =
		(30.0 * u2 - 60.0 * u3 + 30.0 * u4) / duration;

	position = {
		start.x + delta.x * progress,
		start.y + delta.y * progress
	};
	velocity = {
		delta.x * progressRate,
		delta.y * progressRate
	};
}

double JerkLimitedLine::durationSeconds() const
{
	return duration;
}

bool JerkLimitedLine::isValid() const
{
	return valid;
}

}
