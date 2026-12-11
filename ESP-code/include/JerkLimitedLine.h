#pragma once

#include "PolargraphKinematics.h"

namespace polargraph
{

class JerkLimitedLine
{
public:
	JerkLimitedLine();

	bool begin(
		const Point& start,
		const Point& end,
		double maxSpeed,
		double maxAcceleration,
		double maxJerk);
	void sample(double elapsedSeconds, Point& position, Point& velocity) const;
	double durationSeconds() const;
	bool isValid() const;

private:
	Point start;
	Point delta;
	double distance;
	double duration;
	bool valid;
};

}
