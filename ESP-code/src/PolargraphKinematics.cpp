#include "PolargraphKinematics.h"

#include <algorithm>
#include <cmath>

namespace polargraph
{

PolargraphKinematics::PolargraphKinematics(double anchorSpacing)
	: anchorSpacing(anchorSpacing)
{
}

bool PolargraphKinematics::positionFromCableLengths(
	const CableLengths& lengths,
	Point& position) const
{
	if (!std::isfinite(anchorSpacing) || anchorSpacing <= 0.0 ||
		!std::isfinite(lengths.left) || lengths.left <= 0.0 ||
		!std::isfinite(lengths.right) || lengths.right <= 0.0)
	{
		return false;
	}

	const double x =
		(lengths.left * lengths.left - lengths.right * lengths.right +
		 anchorSpacing * anchorSpacing) /
		(2.0 * anchorSpacing);
	double ySquared = lengths.left * lengths.left - x * x;
	const double tolerance =
		1e-12 * std::max(lengths.left * lengths.left, x * x);

	if (ySquared < -tolerance)
	{
		return false;
	}

	ySquared = std::max(0.0, ySquared);
	const Point result = {x, std::sqrt(ySquared)};
	position = result;
	return true;
}

bool PolargraphKinematics::cableLengthsForPosition(
	const Point& position,
	CableLengths& lengths) const
{
	if (!std::isfinite(anchorSpacing) || anchorSpacing <= 0.0 ||
		!std::isfinite(position.x) || !std::isfinite(position.y) ||
		position.y < 0.0)
	{
		return false;
	}

	const double left = std::hypot(position.x, position.y);
	const double right = std::hypot(position.x - anchorSpacing, position.y);
	if (!std::isfinite(left) || left <= 0.0 ||
		!std::isfinite(right) || right <= 0.0)
	{
		return false;
	}

	const CableLengths result = {left, right};
	lengths = result;
	return true;
}

}
