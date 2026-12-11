#include "JerkLimitedLine.h"

#include <algorithm>
#include <cassert>
#include <cmath>

int main()
{
	polargraph::JerkLimitedLine trajectory;
	const polargraph::Point start = {0.0, 0.0};
	const polargraph::Point end = {30.0, 40.0};
	assert(trajectory.begin(start, end, 10.0, 20.0, 100.0));

	polargraph::Point position;
	polargraph::Point velocity;
	trajectory.sample(0.0, position, velocity);
	assert(std::abs(position.x - start.x) < 1e-9);
	assert(std::abs(position.y - start.y) < 1e-9);
	assert(std::abs(velocity.x) < 1e-9 && std::abs(velocity.y) < 1e-9);

	const double duration = trajectory.durationSeconds();
	trajectory.sample(duration, position, velocity);
	assert(std::abs(position.x - end.x) < 1e-9);
	assert(std::abs(position.y - end.y) < 1e-9);
	assert(std::abs(velocity.x) < 1e-9 && std::abs(velocity.y) < 1e-9);
	assert(duration >= 1.875 * 50.0 / 10.0);
	assert(duration >= std::sqrt(5.773502691896258 * 50.0 / 20.0));
	assert(duration >= std::cbrt(60.0 * 50.0 / 100.0));

	const int sampleCount = 10000;
	const double sampleInterval = duration / sampleCount;
	polargraph::Point previousVelocity;
	polargraph::Point initialPosition;
	trajectory.sample(0.0, initialPosition, previousVelocity);
	assert(std::abs(initialPosition.x - start.x) < 1e-9);
	assert(std::abs(initialPosition.y - start.y) < 1e-9);
	double previousAccelerationX = 0.0;
	double previousAccelerationY = 0.0;
	double maxSpeed = 0.0;
	double maxAcceleration = 0.0;
	double maxJerk = 0.0;
	for (int index = 1; index <= sampleCount; ++index)
	{
		polargraph::Point position;
		polargraph::Point velocity;
		trajectory.sample(index * sampleInterval, position, velocity);
		maxSpeed = std::max(maxSpeed, std::hypot(velocity.x, velocity.y));
		const double accelerationX =
			(velocity.x - previousVelocity.x) / sampleInterval;
		const double accelerationY =
			(velocity.y - previousVelocity.y) / sampleInterval;
		maxAcceleration = std::max(
			maxAcceleration,
			std::hypot(accelerationX, accelerationY));
		if (index > 1)
		{
			maxJerk = std::max(
				maxJerk,
				std::hypot(
					(accelerationX - previousAccelerationX) / sampleInterval,
					(accelerationY - previousAccelerationY) / sampleInterval));
		}
		previousVelocity = velocity;
		previousAccelerationX = accelerationX;
		previousAccelerationY = accelerationY;
	}
	assert(maxSpeed <= 10.001);
	assert(maxAcceleration <= 20.1);
	assert(maxJerk <= 100.5);

	assert(!trajectory.begin(start, end, 0.0, 20.0, 100.0));
}
