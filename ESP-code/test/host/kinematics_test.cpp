#include "PolargraphKinematics.h"

#include <cassert>
#include <cmath>

int main()
{
	const double anchorSpacing = 495.0;
	const polargraph::CableLengths initialLengths = {510.0, 510.0};
	polargraph::PolargraphKinematics kinematics(anchorSpacing);

	polargraph::Point start;
	assert(kinematics.positionFromCableLengths(initialLengths, start));
	assert(std::abs(start.x - anchorSpacing / 2.0) < 1e-9);
	assert(std::abs(start.y - std::sqrt(510.0 * 510.0 - start.x * start.x)) < 1e-9);

	const polargraph::Point expected = {100.0, 400.0};
	polargraph::CableLengths lengths;
	assert(kinematics.cableLengthsForPosition(expected, lengths));

	polargraph::Point actual;
	assert(kinematics.positionFromCableLengths(lengths, actual));
	assert(std::abs(actual.x - expected.x) < 1e-9);
	assert(std::abs(actual.y - expected.y) < 1e-9);

	const polargraph::CableLengths impossible = {100.0, 100.0};
	assert(!polargraph::PolargraphKinematics(300.0)
		.positionFromCableLengths(impossible, actual));

	const polargraph::Point aboveAnchors = {100.0, -1.0};
	assert(!kinematics.cableLengthsForPosition(aboveAnchors, lengths));
}
