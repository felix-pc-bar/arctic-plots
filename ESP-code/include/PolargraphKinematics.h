#pragma once

namespace polargraph
{

struct Point
{
	double x;
	double y;
};

struct CableLengths
{
	double left;
	double right;
};

class PolargraphKinematics
{
public:
	explicit PolargraphKinematics(double anchorSpacing);

	bool positionFromCableLengths(const CableLengths& lengths, Point& position) const;
	bool cableLengthsForPosition(const Point& position, CableLengths& lengths) const;

private:
	double anchorSpacing;
};

}
